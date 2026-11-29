# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.interfaces.http import evaluations as eval_http
from app.models.enums import EvaluationRunStatus, OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

repo = EvaluationRepository()
BASE = "/api/v1/evaluations"


@dataclass
class Fixture:
    headers: dict[str, str]
    run_a: Any
    run_b: Any
    questions: dict[str, Any]


async def _question(db: AsyncSession, set_id: Any, text: str, **kw: Any) -> Any:
    return await repo.create_evaluation_question(db, evaluation_set_id=set_id, question=text, **kw)


async def _build(db: AsyncSession, *, summary: dict[str, float] | None = None) -> Fixture:
    _, org, headers = await seed_principal(db, OrganizationRole.admin)
    eval_set = await repo.create_evaluation_set(db, organization_id=org.id, name="Cmp")
    cfg = {"metrics_summary": summary} if summary is not None else {}
    run_a = await repo.create_evaluation_run(db, evaluation_set_id=eval_set.id, config=cfg)
    run_b = await repo.create_evaluation_run(db, evaluation_set_id=eval_set.id, config=cfg)
    q = {
        "regress": await _question(
            db, eval_set.id, "regressing", difficulty="easy", metadata={"tags": ["alpha"]}
        ),
        "improve": await _question(
            db, eval_set.id, "improving", difficulty="hard", metadata={"tags": ["beta", 7]}
        ),
        "same": await _question(db, eval_set.id, "unchanged", difficulty="easy"),
        "only_a": await _question(db, eval_set.id, "only in baseline"),
        "only_b": await _question(db, eval_set.id, "only in candidate"),
    }

    async def result(run: Any, key: str, **kw: Any) -> None:
        await repo.create_evaluation_result(
            db, evaluation_run_id=run.id, evaluation_question_id=q[key].id, **kw
        )

    await result(run_a, "regress", retrieval_score=0.9, details={"status": "completed"})
    await result(
        run_b,
        "regress",
        details={"status": "failed", "error": "provider timeout", "error_type": "Timeout"},
    )
    await result(run_a, "improve", details={"error": "boom"})
    await result(run_b, "improve", retrieval_score=0.8)
    await result(run_a, "same", retrieval_score=0.5)
    await result(run_b, "same", retrieval_score=0.52)
    await result(run_a, "only_a", retrieval_score=0.4)
    await result(run_b, "only_b", retrieval_score=0.4)
    await db.commit()
    return Fixture(headers, run_a, run_b, q)


def _ids(body: dict[str, Any]) -> set[str]:
    return {c["question"] for c in body["cases"]}


@pytest.mark.asyncio
async def test_compare_flags_regressions_improvements_and_one_sided_cases(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    fx = await _build(db_session)
    params = {"run_a": str(fx.run_a.id), "run_b": str(fx.run_b.id)}
    resp = await cov_client.get(f"{BASE}/compare", headers=fx.headers, params=params)
    assert resp.status_code == 200
    body = resp.json()
    by_q = {c["question"]: c for c in body["cases"]}
    assert by_q["regressing"]["regression"] is True
    assert by_q["improving"]["improvement"] is True
    assert by_q["unchanged"]["regression"] is False and by_q["unchanged"]["improvement"] is False
    assert by_q["only in baseline"]["regression"] is True
    assert by_q["only in candidate"]["improvement"] is True
    assert body["regression_count"] == 2
    assert body["improvement_count"] == 2
    assert body["filters_applied"] == {}

    improvements = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={**params, "case_status": "improvement"}
    )
    assert _ids(improvements.json()) == {"improving", "only in candidate"}
    regressions = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={**params, "case_status": "regression"}
    )
    assert _ids(regressions.json()) == {"regressing", "only in baseline"}
    failed = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={**params, "case_status": "failed_any"}
    )
    assert _ids(failed.json()) == {"regressing", "improving"}


@pytest.mark.asyncio
async def test_compare_filters_by_failure_type_tags_and_difficulty(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    fx = await _build(db_session)
    params = {"run_a": str(fx.run_a.id), "run_b": str(fx.run_b.id)}
    by_type = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={**params, "failure_type": "Timeout"}
    )
    assert _ids(by_type.json()) == {"regressing"}
    assert by_type.json()["filters_applied"] == {"failure_type": "Timeout"}

    by_tag = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={**params, "tags": "beta, ,missing"}
    )
    assert _ids(by_tag.json()) == {"improving"}
    assert by_tag.json()["filters_applied"] == {"tags": ["beta", "missing"]}

    by_difficulty = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={**params, "difficulty": "hard"}
    )
    assert _ids(by_difficulty.json()) == {"improving"}
    assert by_difficulty.json()["filters_applied"] == {"difficulty": "hard"}


@pytest.mark.asyncio
async def test_compare_unknown_or_foreign_runs_are_404(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    fx = await _build(db_session)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    good = str(fx.run_a.id)
    missing = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={"run_a": str(uuid4()), "run_b": good}
    )
    assert (missing.status_code, missing.json()["detail"]) == (404, "Baseline run not found")
    missing_b = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={"run_a": good, "run_b": str(uuid4())}
    )
    assert (missing_b.status_code, missing_b.json()["detail"]) == (404, "Comparison run not found")
    foreign = await cov_client.get(
        f"{BASE}/compare", headers=other_headers, params={"run_a": good, "run_b": good}
    )
    assert (foreign.status_code, foreign.json()["detail"]) == (404, "Baseline run not found")
    bad_a = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={"run_a": "bad", "run_b": good}
    )
    assert bad_a.json()["detail"] == "Baseline run not found"
    bad_b = await cov_client.get(
        f"{BASE}/compare", headers=fx.headers, params={"run_a": good, "run_b": "bad"}
    )
    assert bad_b.json()["detail"] == "Comparison run not found"


@pytest.mark.asyncio
async def test_export_csv_labels_unchanged_metrics_and_cases(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    fx = await _build(db_session, summary={"retrieval_hit_rate": 0.5})
    resp = await cov_client.get(
        f"{BASE}/compare/export",
        headers=fx.headers,
        params={"run_a": str(fx.run_a.id), "run_b": str(fx.run_b.id)},
    )
    assert resp.status_code == 200
    lines = resp.text.splitlines()
    metric_row = next(line for line in lines if line.startswith("Retrieval Hit Rate"))
    assert metric_row.endswith("unchanged")
    case_row = next(line for line in lines if line.startswith("unchanged,"))
    assert case_row.endswith("unchanged")


def test_case_regression_and_improvement_on_status_flips() -> None:
    def resp(status: str, **scores: float) -> Any:
        base = {
            "retrieval_score": None,
            "faithfulness_score": None,
            "citation_accuracy_score": None,
            "answer_relevance_score": None,
        }
        base.update(scores)
        return eval_http.EvaluationRunResultResponse.model_construct(status=status, **base)

    assert eval_http._is_case_regression(resp("completed"), resp("failed")) is True
    assert eval_http._is_case_improvement(resp("failed"), resp("completed")) is True
    assert eval_http._is_case_regression(resp("completed"), resp("completed")) is False
    assert (
        eval_http._is_case_improvement(
            resp("completed", faithfulness_score=0.2), resp("completed", faithfulness_score=0.9)
        )
        is True
    )
    assert (
        eval_http._is_case_regression(
            resp("completed", faithfulness_score=0.9), resp("completed", faithfulness_score=0.2)
        )
        is True
    )
    assert eval_http._metric_float({"x": "0.5"}, "x") is None
    assert eval_http._metric_float({"x": True}, "x") is None
    assert eval_http._metric_float({"x": 2}, "x") == 2.0


@pytest.mark.asyncio
async def test_run_detail_derives_status_and_default_failure_reason(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    fx = await _build(db_session)
    fx.run_a.status = EvaluationRunStatus.failed.value
    await db_session.commit()
    detail = await cov_client.get(f"{BASE}/runs/{fx.run_a.id}", headers=fx.headers)
    assert detail.status_code == 200
    body = detail.json()
    statuses = {r["question"]: r["status"] for r in body["results"]["items"]}
    # no explicit status but an error recorded -> failed; otherwise completed
    assert statuses["improving"] == "failed"
    assert statuses["unchanged"] == "completed"
    assert body["failure_reason"] == "boom"


@pytest.mark.asyncio
async def test_failed_run_without_failed_results_reports_generic_reason(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    eval_set = await repo.create_evaluation_set(db_session, organization_id=org.id, name="Gen")
    run = await repo.create_evaluation_run(db_session, evaluation_set_id=eval_set.id, config={})
    run.status = EvaluationRunStatus.failed.value
    await db_session.commit()
    detail = await cov_client.get(f"{BASE}/runs/{run.id}", headers=headers)
    assert detail.status_code == 200
    body = detail.json()
    assert body["failure_reason"] == (
        "Evaluation run failed. Inspect question-level results for details."
    )
    assert body["failure_type"] == "EvaluationRunFailed"


@pytest.mark.asyncio
async def test_run_list_ignores_malformed_set_filter(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    fx = await _build(db_session)
    listed = await cov_client.get(
        f"{BASE}/runs", headers=fx.headers, params={"evaluation_set_id": "not-a-uuid"}
    )
    assert listed.status_code == 200
    assert listed.json()["total"] == 2


def test_request_id_prefers_state_then_header() -> None:
    from starlette.datastructures import Headers
    from types import SimpleNamespace

    def request(state_rid: object = None, header: str | None = None) -> Any:
        state = SimpleNamespace() if state_rid is None else SimpleNamespace(request_id=state_rid)
        return SimpleNamespace(
            state=state, headers=Headers({"x-request-id": header} if header else {})
        )

    helper = eval_http._request_id_from_request
    assert helper(request("rid-state", "rid-header")) == "rid-state"
    assert helper(request("  ", "rid-header")) == "rid-header"
    assert helper(request()) is None
