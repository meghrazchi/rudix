"""Coverage for benchmark, model-profile and language-breakdown routes in evaluations.py."""

import os
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.interfaces.http import evaluations as eval_http
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

repo = EvaluationRepository()


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncSession:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def enqueued(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    async def _fake_enqueue(task: Any, *args: Any, **kwargs: Any) -> None:
        calls.append(args)

    monkeypatch.setattr(eval_http, "enqueue", _fake_enqueue)
    return calls


async def _seed(
    db: AsyncSession, role: OrganizationRole = OrganizationRole.admin
) -> tuple[User, Organization]:
    org = Organization(name="Eval Org", slug=f"ev-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"ev-{uuid4().hex[:8]}",
        email=f"ev-{uuid4().hex[:8]}@example.com",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user, org


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


# --- pure helpers -----------------------------------------------------------


def test_id_helpers_reject_bad_principals() -> None:
    no_org = SimpleNamespace(organization_id=None, user_id=str(uuid4()))
    bad_org = SimpleNamespace(organization_id="x", user_id=str(uuid4()))
    bad_user = SimpleNamespace(organization_id=str(uuid4()), user_id="x")
    for principal, helper in (
        (no_org, eval_http._organization_id_from_principal),
        (bad_org, eval_http._organization_id_from_principal),
        (bad_user, eval_http._user_id_from_principal),
    ):
        with pytest.raises(HTTPException) as exc:
            helper(principal)  # type: ignore[arg-type]
        assert exc.value.status_code in {400, 401, 403}


def test_parse_run_id_and_mapping_helpers() -> None:
    with pytest.raises(HTTPException) as exc:
        eval_http._parse_evaluation_run_id("nope")
    assert exc.value.status_code in {400, 404, 422}
    assert eval_http._normalize_mapping({"a": 1}) == {"a": 1}
    assert eval_http._normalize_mapping("text") == {}
    assert eval_http._metric_float({"x": 0.5}, "x") == 0.5
    assert eval_http._metric_float({"x": True}, "x") is None
    assert eval_http._metric_float({}, "x") is None


def test_extract_local_model_metrics_ignores_bools_and_strings() -> None:
    metrics = eval_http._extract_local_model_metrics(
        {
            "invalid_json_rate": 0.1,
            "timeout_rate": True,
            "fallback_frequency": "high",
            "tokens_per_second": 12,
        }
    )
    assert metrics.invalid_json_rate == 0.1
    assert metrics.timeout_rate is None
    assert metrics.fallback_frequency is None
    assert metrics.tokens_per_second == 12.0


def _run(profile: str | None, summary: object, run_id: object = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=run_id or uuid4(),
        provider_profile=profile,
        provider_type="ollama",
        config={"metrics_summary": summary} if summary is not None else "bad-config",
    )


def test_aggregate_profile_summary_averages_and_ignores_invalid_values() -> None:
    runs = [
        _run(
            "local_profile", {"retrieval_hit_rate": 0.8, "timeout_rate": 0.2, "cost_usd_total": 1}
        ),
        _run("local_profile", {"retrieval_hit_rate": 0.6, "timeout_rate": True}),
        _run("local_profile", None),
        _run("cloud_baseline", {"retrieval_hit_rate": 1.0}),
    ]
    summary = eval_http._aggregate_provider_profile_summary(runs, "local_profile")  # type: ignore[arg-type]
    assert summary.run_count == 3
    assert summary.latest_run_id == str(runs[0].id)
    assert summary.provider_type == "ollama"
    assert summary.retrieval_hit_rate == pytest.approx(0.7)
    assert summary.cost_usd_total == 1.0
    assert summary.local_model_metrics is not None
    assert summary.local_model_metrics.timeout_rate == pytest.approx(0.2)

    empty = eval_http._aggregate_provider_profile_summary(runs, "fallback_profile")  # type: ignore[arg-type]
    assert empty.run_count == 0
    assert empty.retrieval_hit_rate is None

    cloud = eval_http._aggregate_provider_profile_summary(runs, "cloud_baseline")  # type: ignore[arg-type]
    assert cloud.local_model_metrics is None


def test_mean_floats_rounds_and_handles_empty() -> None:
    assert eval_http._mean_floats([]) is None
    assert eval_http._mean_floats([1.0, 0.0, 0.0]) == 0.3333


# --- benchmark suites -------------------------------------------------------


@pytest.mark.asyncio
async def test_benchmark_suite_catalog_is_listed_for_viewers(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _seed(db_session, OrganizationRole.viewer)
    response = await client.get("/api/v1/evaluations/benchmark-suites", headers=_h(user, org))
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == len(body["items"]) >= 1
    ids = {item["suite_id"] for item in body["items"]}
    assert "qa_basic" in ids
    assert all(item["case_count"] > 0 for item in body["items"])


@pytest.mark.asyncio
async def test_trigger_benchmark_creates_set_run_and_enqueues(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[tuple[Any, ...]]
) -> None:
    user, org = await _seed(db_session)
    response = await client.post(
        "/api/v1/evaluations/benchmark-suites/qa_basic/run",
        json={"suite_id": "qa_basic", "provider_profile": "cloud_baseline"},
        headers=_h(user, org),
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["suite_id"] == "qa_basic"
    assert body["provider_profile"] == "cloud_baseline"
    assert enqueued == [(body["evaluation_run_id"],)]

    detail = await client.get(
        f"/api/v1/evaluations/runs/{body['evaluation_run_id']}", headers=_h(user, org)
    )
    assert detail.status_code == 200


@pytest.mark.asyncio
async def test_trigger_benchmark_conflicts_while_run_is_active(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[tuple[Any, ...]]
) -> None:
    user, org = await _seed(db_session)
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org.id, name="Mine")
    await repo.create_evaluation_run(
        db_session, evaluation_set_id=eval_set.id, status="running", config={}
    )
    await db_session.commit()

    response = await client.post(
        "/api/v1/evaluations/benchmark-suites/qa_basic/run",
        json={"suite_id": "qa_basic", "evaluation_set_id": str(eval_set.id)},
        headers=_h(user, org),
    )
    assert response.status_code == 409
    assert "active evaluation run" in response.json()["detail"]
    assert enqueued == []


@pytest.mark.asyncio
async def test_trigger_benchmark_validation_and_isolation(
    client: AsyncClient, db_session: AsyncSession, enqueued: list[tuple[Any, ...]]
) -> None:
    user, org = await _seed(db_session)
    member, member_org = await _seed(db_session, OrganizationRole.member)
    _, other_org = await _seed(db_session)
    foreign_set = await repo.create_evaluation_set(
        db_session, organization_id=other_org.id, name="Foreign"
    )
    await db_session.commit()
    url = "/api/v1/evaluations/benchmark-suites/{}/run"

    unknown = await client.post(
        url.format("nope"), json={"suite_id": "nope"}, headers=_h(user, org)
    )
    bad_uuid = await client.post(
        url.format("qa_basic"),
        json={"suite_id": "qa_basic", "evaluation_set_id": "not-a-uuid"},
        headers=_h(user, org),
    )
    foreign = await client.post(
        url.format("qa_basic"),
        json={"suite_id": "qa_basic", "evaluation_set_id": str(foreign_set.id)},
        headers=_h(user, org),
    )
    forbidden = await client.post(
        url.format("qa_basic"), json={"suite_id": "qa_basic"}, headers=_h(member, member_org)
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Benchmark suite not found"
    assert bad_uuid.status_code == 400
    assert foreign.status_code == 404
    assert foreign.json()["detail"] == "Evaluation set not found"
    assert forbidden.status_code == 403
    assert enqueued == []


# --- model profile report ---------------------------------------------------


@pytest.mark.asyncio
async def test_model_profile_report_aggregates_profiles_and_recommendations(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _seed(db_session, OrganizationRole.member)
    _, other_org = await _seed(db_session)
    now = datetime.now(UTC)
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org.id, name="S")
    foreign_set = await repo.create_evaluation_set(
        db_session, organization_id=other_org.id, name="F"
    )
    good = {
        "retrieval_hit_rate": 0.95,
        "citation_accuracy_score": 0.95,
        "faithfulness_score": 0.95,
        "answer_relevance_score": 0.95,
        "not_found_rate": 0.0,
        "invalid_json_rate": 0.0,
    }
    for target, profile, summary in (
        (eval_set, "cloud_baseline", good),
        (eval_set, "local_profile", {**good, "retrieval_hit_rate": 0.1}),
        (eval_set, "fallback_profile", {**good, "tokens_per_second": 9}),
        (foreign_set, "local_profile", good),
    ):
        run = await repo.create_evaluation_run(
            db_session,
            evaluation_set_id=target.id,
            status="completed",
            config={"metrics_summary": summary},
        )
        run.provider_profile = profile
        run.completed_at = now
    await db_session.commit()

    response = await client.get("/api/v1/evaluations/model-profile-report", headers=_h(user, org))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["organization_id"] == str(org.id)
    by_profile = {p["provider_profile"]: p for p in body["profiles"]}
    assert set(by_profile) == {"cloud_baseline", "local_profile", "fallback_profile"}
    assert by_profile["local_profile"]["run_count"] == 1
    assert by_profile["local_profile"]["retrieval_hit_rate"] == pytest.approx(0.1)
    recs = {r["provider_profile"]: r for r in body["release_gate_recommendations"]}
    assert set(recs) == {"local_profile", "fallback_profile"}
    assert recs["local_profile"]["is_ready"] is False
    assert any("retrieval_hit_rate" in c for c in recs["local_profile"]["failing_checks"])
    assert recs["fallback_profile"]["is_ready"] is True

    scoped = await client.get(
        f"/api/v1/evaluations/model-profile-report?evaluation_set_id={uuid4()}",
        headers=_h(user, org),
    )
    assert scoped.status_code == 200
    scoped_profiles = {p["provider_profile"]: p["run_count"] for p in scoped.json()["profiles"]}
    assert scoped_profiles == {"cloud_baseline": 0, "local_profile": 0}
    assert scoped.json()["release_gate_recommendations"] == []

    # A malformed set id is ignored rather than rejected.
    malformed = await client.get(
        "/api/v1/evaluations/model-profile-report?evaluation_set_id=zzz", headers=_h(user, org)
    )
    assert malformed.status_code == 200
    assert malformed.json()["evaluation_set_id"] == "zzz"
    assert len(malformed.json()["profiles"]) == 3


# --- language breakdown -----------------------------------------------------


@pytest.mark.asyncio
async def test_language_breakdown_groups_by_question_language(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _seed(db_session, OrganizationRole.viewer)
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org.id, name="Lang")
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=eval_set.id, config={})

    async def _add(lang: str | None, expected: str | None, **kwargs: Any) -> Any:
        question = await repo.create_evaluation_question(
            db_session,
            evaluation_set_id=eval_set.id,
            question=f"q-{uuid4().hex[:5]}",
            question_language=lang,
            expected_answer_language=expected,
        )
        result = await repo.create_evaluation_result(
            db_session,
            evaluation_run_id=run.id,
            evaluation_question_id=question.id,
            **kwargs,
        )
        return result

    await _add(
        "en",
        "en",
        retrieval_score=1.0,
        faithfulness_score=0.5,
        citation_accuracy_score=1.0,
        answer_relevance_score=0.75,
        latency_ms=100,
        details={"cost_usd": 0.25, "not_found": True},
    )
    stored = await _add("en", "en", retrieval_score=0.0, latency_ms=300, details={"cost_usd": 0.5})
    stored.language_match_score = 0.5
    detected = await _add("en", "en", details={})
    detected.detected_answer_language = "de"
    await _add("en", "en", generated_answer="The quick brown fox jumps over the lazy dog today.")
    await _add("de", None, details={"error": "provider timeout"})
    await _add(None, None, retrieval_score=1.0)
    await db_session.commit()

    response = await client.get(
        f"/api/v1/evaluations/runs/{run.id}/language-breakdown", headers=_h(user, org)
    )
    assert response.status_code == 200, response.text
    body = response.json()
    items = {i["language"]: i for i in body["items"]}
    assert set(items) == {"en", "de", "unlabelled"}
    en = items["en"]
    assert en["question_count"] == 4
    assert en["success_count"] == 4
    assert en["retrieval_hit_rate"] == 0.5
    assert en["latency_ms_average"] == 200.0
    assert en["cost_usd_total"] == 0.75
    assert en["not_found_rate"] == 0.25
    assert en["language_adherence_score"] is not None
    assert en["has_insufficient_coverage"] is True
    de = items["de"]
    assert de["success_count"] == 0
    assert de["retrieval_hit_rate"] is None
    assert items["unlabelled"]["has_insufficient_coverage"] is False
    assert body["coverage_warning_languages"] == ["de", "en"]


@pytest.mark.asyncio
async def test_language_breakdown_hides_runs_of_other_organizations(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _seed(db_session)
    _, other_org = await _seed(db_session)
    foreign_set = await repo.create_evaluation_set(
        db_session, organization_id=other_org.id, name="Foreign"
    )
    foreign_run = await repo.create_evaluation_run(
        db_session, evaluation_set_id=foreign_set.id, config={}
    )
    await db_session.commit()
    response = await client.get(
        f"/api/v1/evaluations/runs/{foreign_run.id}/language-breakdown", headers=_h(user, org)
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Evaluation run not found"
