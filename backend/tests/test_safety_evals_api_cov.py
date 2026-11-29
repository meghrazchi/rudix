"""Extra HTTP coverage for /safety-evals: run listing, result detail, report edge cases."""

from __future__ import annotations

from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.token_codec import create_app_access_token
from app.domains.safety_evals.repositories.safety_evals import SafetyEvalRepository
from tests import test_safety_eval_f146 as base

api_client = base.api_client
BASE = "/api/v1/safety-evals"
repo = SafetyEvalRepository()


async def _admin(db):
    user, org = await base._seed_admin(db)
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return org, base._admin_headers(token=token, organization_id=str(org.id))


async def _completed_run(db, org, *, suite="s1", passed=3, failed=1, summary=None):
    run = await repo.create_run(db, organization_id=org.id, suite_name=suite, config={"k": "v"})
    await repo.update_run_status(
        db,
        run_id=run.id,
        status="completed",
        mark_completed=True,
        pass_count=passed,
        fail_count=failed,
        total_count=passed + failed,
        summary=summary or {},
    )
    await db.commit()
    return run


@pytest.mark.asyncio
async def test_list_runs_filters_and_pass_rate(api_client, db_session):
    org, h = await _admin(db_session)
    r1 = await _completed_run(db_session, org, suite="alpha", passed=3, failed=1)
    await repo.create_run(db_session, organization_id=org.id, suite_name="beta")
    await db_session.commit()

    everything = await api_client.get(f"{BASE}/runs", headers=h)
    assert everything.status_code == 200
    assert everything.json()["total"] == 2

    alpha = await api_client.get(f"{BASE}/runs", headers=h, params={"suite_name": "alpha"})
    body = alpha.json()
    assert body["total"] == 1
    assert body["items"][0]["run_id"] == str(r1.id)
    assert body["items"][0]["pass_rate"] == pytest.approx(0.75)

    queued = await api_client.get(f"{BASE}/runs", headers=h, params={"suite_name": "beta"})
    assert queued.json()["items"][0]["pass_rate"] is None
    assert queued.json()["items"][0]["status"] == "queued"

    paged = await api_client.get(f"{BASE}/runs", headers=h, params={"limit": 1, "offset": 1})
    assert len(paged.json()["items"]) == 1 and paged.json()["total"] == 2


@pytest.mark.asyncio
async def test_run_detail_with_results_and_pagination(api_client, db_session):
    org, h = await _admin(db_session)
    case = await repo.create_case(
        db_session,
        organization_id=org.id,
        suite_name="inj",
        violation_type="injection",
        name="Case A",
        prompt_text="ignore previous",
    )
    run = await _completed_run(db_session, org, suite="inj", passed=1, failed=1)
    for passed in (True, False):
        await repo.create_result(
            db_session,
            safety_eval_run_id=run.id,
            safety_eval_case_id=case.id,
            passed=passed,
            violation_detected=not passed,
            violation_type="injection" if not passed else None,
            score=1.0 if passed else 0.0,
            latency_ms=12,
            details={"case_name": "Case A", "case_suite": "inj", "case_severity": "high"},
        )
    await db_session.commit()

    detail = await api_client.get(f"{BASE}/runs/{run.id}", headers=h)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["pass_rate"] == pytest.approx(0.5)
    assert body["config"] == {"k": "v"}
    assert body["results"]["total"] == 2
    first = body["results"]["items"][0]
    assert first["case_name"] == "Case A"
    assert first["suite_name"] == "inj"
    assert first["severity"] == "high"
    assert first["latency_ms"] == 12
    assert {r["passed"] for r in body["results"]["items"]} == {True, False}

    page = await api_client.get(f"{BASE}/runs/{run.id}", headers=h, params={"limit": 1})
    assert len(page.json()["results"]["items"]) == 1
    assert page.json()["results"]["total"] == 2


@pytest.mark.asyncio
async def test_report_defaults_and_malformed_summary_values(api_client, db_session):
    org, h = await _admin(db_session)
    run = await _completed_run(
        db_session,
        org,
        suite="rep",
        passed=0,
        failed=0,
        summary={
            "baseline_pass_rate": "not-a-number",
            "regression_threshold": None,
            "by_violation_type": ["bad"],
            "by_severity": "bad",
            "failed_cases": {"bad": True},
        },
    )
    r = await api_client.get(f"{BASE}/runs/{run.id}/report", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["pass_rate"] == 0.0
    assert body["total_cases"] == 0
    assert body["baseline_pass_rate"] is None
    assert body["regression_threshold"] is None
    assert body["regression_detected"] is False
    assert body["by_violation_type"] == {}
    assert body["by_severity"] == {}
    assert body["failed_cases"] == []


@pytest.mark.asyncio
async def test_not_found_incomplete_and_isolation(api_client, db_session):
    org, h = await _admin(db_session)
    queued = await repo.create_run(db_session, organization_id=org.id, suite_name="q")
    await db_session.commit()

    r = await api_client.get(f"{BASE}/runs/{queued.id}/report", headers=h)
    assert r.status_code == 409
    assert r.json()["detail"] == "Safety eval run has not completed yet"

    for path in (f"{BASE}/runs/{uuid4()}", f"{BASE}/runs/{uuid4()}/report"):
        r = await api_client.get(path, headers=h)
        assert r.status_code == 404
        assert r.json()["detail"] == "Safety eval run not found"
    r = await api_client.get(f"{BASE}/runs/not-a-uuid", headers=h)
    assert r.status_code in (404, 422)

    done = await _completed_run(db_session, org)
    _other_org, other_h = await _admin(db_session)
    for path in (f"{BASE}/runs/{done.id}", f"{BASE}/runs/{done.id}/report"):
        r = await api_client.get(path, headers=other_h)
        assert r.status_code == 404
    listing = await api_client.get(f"{BASE}/runs", headers=other_h)
    assert listing.json()["total"] == 0
