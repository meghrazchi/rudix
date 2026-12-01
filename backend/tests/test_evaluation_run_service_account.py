"""Service-account access to start and poll evaluation runs (nightly accuracy eval).

``ci/scripts/accuracy_eval_runner.py`` starts a run with ``POST /evaluations/run`` and polls
``GET /evaluations/runs/{evaluation_run_id}`` with a ``svc_`` token. The ``evaluations:run``
scope admits both routes; people keep their role checks.

Covers the success path (no ``users.id`` recorded for a service account), a missing scope,
an admin user, and cross-organization isolation.

Run:
    pytest tests/test_evaluation_run_service_account.py -v
"""

from __future__ import annotations

import os
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.interfaces.http import evaluations as evaluations_api
from app.main import app
from app.models.enums import EvaluationRunStatus, OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User

_SCOPE_DENIED = "Token does not have the required scopes"


class _FakeTaskResult:
    def __init__(self, task_id: str) -> None:
        self.id = task_id


class _FakeRunEvaluationTask:
    def __init__(self) -> None:
        self.delay_calls: list[dict[str, Any]] = []

    def delay(self, evaluation_run_id: str, **kwargs: Any) -> _FakeTaskResult:
        self.delay_calls.append({"evaluation_run_id": evaluation_run_id, **kwargs})
        return _FakeTaskResult(task_id=f"eval-task-{len(self.delay_calls)}")


@pytest_asyncio.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch,
    db_session: AsyncSession,
) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(settings, "evaluation_prevent_duplicate_active_runs", False)
    get_auth_provider.cache_clear()

    async def _override_db() -> AsyncSession:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as http:
        yield http
    app.dependency_overrides.clear()


@pytest.fixture
def fake_task(monkeypatch: pytest.MonkeyPatch) -> _FakeRunEvaluationTask:
    fake = _FakeRunEvaluationTask()
    monkeypatch.setattr(evaluations_api, "run_evaluation_task", fake)
    return fake


async def _make_admin(db_session: AsyncSession) -> tuple[User, Organization]:
    org = Organization(name=f"Org-{uuid4().hex[:6]}", slug=f"org-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"u-{uuid4().hex[:8]}",
        email=f"u-{uuid4().hex[:8]}@test.com",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.admin.value
        )
    )
    await db_session.commit()
    return user, org


def _user_headers(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id,
        organization_id=str(org.id),
        expires_in_seconds=600,
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


async def _svc_headers(
    client: AsyncClient,
    admin: User,
    org: Organization,
    scopes: list[str],
) -> dict[str, str]:
    """Create a service account through the admin API and return its bearer headers."""
    admin_headers = _user_headers(admin, org)
    account = await client.post(
        "/api/v1/admin/service-accounts",
        headers=admin_headers,
        json={"name": "github-ci", "environment": "ci", "scopes": scopes},
    )
    assert account.status_code == 201, account.text
    token = await client.post(
        f"/api/v1/admin/service-accounts/{account.json()['id']}/tokens",
        headers=admin_headers,
        json={"name": "accuracy-eval"},
    )
    assert token.status_code == 201, token.text
    return {
        "Authorization": f"Bearer {token.json()['raw_token']}",
        "X-Organization-ID": str(org.id),
    }


async def _make_set(db_session: AsyncSession, org: Organization) -> str:
    evset = await EvaluationRepository().create_evaluation_set(
        db_session, organization_id=org.id, name=f"Set-{uuid4().hex[:6]}"
    )
    await db_session.commit()
    return str(evset.id)


async def _make_completed_run(db_session: AsyncSession, set_id: str) -> str:
    run = await EvaluationRepository().create_evaluation_run(
        db_session,
        evaluation_set_id=UUID(set_id),
        status=EvaluationRunStatus.completed.value,
        config={"metrics_summary": {"retrieval_hit_rate": 0.9}},
    )
    await db_session.commit()
    return str(run.id)


def _run_body(set_id: str) -> dict[str, Any]:
    return {"evaluation_set_id": set_id, "config": {"run_name": "CI accuracy eval (nightly)"}}


# ---------------------------------------------------------------------------
# Success path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_service_account_starts_and_polls_run(
    client: AsyncClient, db_session: AsyncSession, fake_task: _FakeRunEvaluationTask
) -> None:
    admin, org = await _make_admin(db_session)
    set_id = await _make_set(db_session, org)
    headers = await _svc_headers(client, admin, org, ["evaluations:run", "quality_gates:run"])

    started = await client.post("/api/v1/evaluations/run", headers=headers, json=_run_body(set_id))
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "queued"
    run_id = started.json()["evaluation_run_id"]

    # The worker gets no user: a service account id is not a users.id.
    assert len(fake_task.delay_calls) == 1
    assert fake_task.delay_calls[0]["user_id"] is None
    assert fake_task.delay_calls[0]["organization_id"] == str(org.id)

    detail = await client.get(f"/api/v1/evaluations/runs/{run_id}?limit=1", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["evaluation_set_id"] == set_id
    assert detail.json()["status"] == "queued"
    assert detail.json()["config"]["run_name"] == "CI accuracy eval (nightly)"

    audits = (
        (
            await db_session.execute(
                select(AuditLog).where(
                    AuditLog.organization_id == org.id,
                    AuditLog.action.in_(["evaluation.run.requested", "evaluation.run.queued"]),
                )
            )
        )
        .scalars()
        .all()
    )
    assert {audit.action for audit in audits} == {
        "evaluation.run.requested",
        "evaluation.run.queued",
    }
    for audit in audits:
        assert audit.user_id is None
        assert audit.metadata_json["actor_type"] == "service_account"
        assert audit.metadata_json["service_account_id"]
        assert audit.metadata_json["credential_id"]
        assert "raw_token" not in audit.metadata_json


@pytest.mark.asyncio
async def test_completed_run_is_listed_for_quality_gate_latest(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    """The quality gate runner's ``latest`` lookup finds the nightly run by set and status."""
    admin, org = await _make_admin(db_session)
    set_id = await _make_set(db_session, org)
    run_id = await _make_completed_run(db_session, set_id)
    headers = await _svc_headers(client, admin, org, ["evaluations:run"])

    listing = await client.get(
        f"/api/v1/evaluations/runs?evaluation_set_id={set_id}&status=completed&limit=50",
        headers=headers,
    )
    assert listing.status_code == 200, listing.text
    assert [item["evaluation_run_id"] for item in listing.json()["items"]] == [run_id]


@pytest.mark.asyncio
async def test_admin_user_start_still_records_user(
    client: AsyncClient, db_session: AsyncSession, fake_task: _FakeRunEvaluationTask
) -> None:
    admin, org = await _make_admin(db_session)
    set_id = await _make_set(db_session, org)

    started = await client.post(
        "/api/v1/evaluations/run", headers=_user_headers(admin, org), json=_run_body(set_id)
    )
    assert started.status_code == 202, started.text
    assert fake_task.delay_calls[0]["user_id"] == str(admin.id)

    audit = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.organization_id == org.id,
                AuditLog.action == "evaluation.run.requested",
            )
        )
    ).scalar_one()
    assert audit.user_id == admin.id
    assert "actor_type" not in audit.metadata_json

    detail = await client.get(
        f"/api/v1/evaluations/runs/{started.json()['evaluation_run_id']}",
        headers=_user_headers(admin, org),
    )
    assert detail.status_code == 200, detail.text


# ---------------------------------------------------------------------------
# Missing scope
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_token_without_evaluations_run_cannot_start(
    client: AsyncClient, db_session: AsyncSession, fake_task: _FakeRunEvaluationTask
) -> None:
    """``quality_gates:run`` alone reads runs but must not start one."""
    admin, org = await _make_admin(db_session)
    set_id = await _make_set(db_session, org)
    headers = await _svc_headers(client, admin, org, ["quality_gates:run"])

    started = await client.post("/api/v1/evaluations/run", headers=headers, json=_run_body(set_id))
    assert started.status_code == 403
    assert started.json()["detail"] == _SCOPE_DENIED
    assert fake_task.delay_calls == []


@pytest.mark.asyncio
async def test_unrelated_scope_cannot_start_or_read_run(
    client: AsyncClient, db_session: AsyncSession, fake_task: _FakeRunEvaluationTask
) -> None:
    admin, org = await _make_admin(db_session)
    set_id = await _make_set(db_session, org)
    run_id = await _make_completed_run(db_session, set_id)
    headers = await _svc_headers(client, admin, org, ["documents:read"])

    started = await client.post("/api/v1/evaluations/run", headers=headers, json=_run_body(set_id))
    assert started.status_code == 403
    assert started.json()["detail"] == _SCOPE_DENIED

    detail = await client.get(f"/api/v1/evaluations/runs/{run_id}", headers=headers)
    assert detail.status_code == 403
    assert detail.json()["detail"] == _SCOPE_DENIED
    assert fake_task.delay_calls == []


# ---------------------------------------------------------------------------
# Cross-organization isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_other_org_token_cannot_start_or_read_run(
    client: AsyncClient, db_session: AsyncSession, fake_task: _FakeRunEvaluationTask
) -> None:
    _admin_a, org_a = await _make_admin(db_session)
    set_a = await _make_set(db_session, org_a)
    run_a = await _make_completed_run(db_session, set_a)

    admin_b, org_b = await _make_admin(db_session)
    headers_b = await _svc_headers(client, admin_b, org_b, ["evaluations:run"])
    # Point the org header at org A: the token's own organization must still win.
    headers_b["X-Organization-ID"] = str(org_a.id)

    started = await client.post("/api/v1/evaluations/run", headers=headers_b, json=_run_body(set_a))
    assert started.status_code == 404
    assert started.json()["detail"] == "Evaluation set not found"
    assert fake_task.delay_calls == []

    detail = await client.get(f"/api/v1/evaluations/runs/{run_a}", headers=headers_b)
    assert detail.status_code == 404
    assert detail.json()["detail"] == "Evaluation run not found"
