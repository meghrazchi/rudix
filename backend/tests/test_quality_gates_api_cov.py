"""Extra HTTP coverage for /quality-gates: baselines, runs, reports, overrides."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.domains.quality_gates.repositories.quality_gates import QualityGateRepository
from app.models.enums import OrganizationRole
from tests import test_quality_gate_f149 as base

gate_client = base.gate_client
BASE = "/api/v1/quality-gates"


async def _gate(db, user, org, thresholds, baseline_eval=None, name="Gate"):
    gate = await QualityGateRepository().create_gate(
        db,
        organization_id=org.id,
        name=name,
        description=None,
        thresholds=thresholds,
        baseline_evaluation_run_id=baseline_eval,
        baseline_safety_run_id=None,
        created_by_id=user.id,
    )
    await db.commit()
    return gate


@pytest.mark.asyncio
async def test_create_gate_with_baselines_and_unknown_baselines(gate_client, db_session):
    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    _, other_org = await base._make_org_user(db_session)
    foreign = await base._seed_eval_run(db_session, other_org, summary={})
    eval_id = await base._seed_eval_run(db_session, org, summary={"faithfulness_score": 0.8})
    safety_id = await base._seed_safety_run(db_session, org)

    ok = await gate_client.post(
        BASE,
        json={
            "name": "With baselines",
            "thresholds": {"faithfulness_score_min": 0.5},
            "baseline_evaluation_run_id": eval_id,
            "baseline_safety_run_id": safety_id,
        },
        headers=h,
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["baseline_evaluation_run_id"] == eval_id
    assert ok.json()["baseline_safety_run_id"] == safety_id
    assert ok.json()["thresholds"] == {"faithfulness_score_min": 0.5}

    missing_eval = await gate_client.post(
        BASE,
        json={"name": "x", "thresholds": {}, "baseline_evaluation_run_id": str(uuid4())},
        headers=h,
    )
    assert missing_eval.status_code == 404
    assert missing_eval.json()["detail"] == "Baseline evaluation run not found"

    missing_safety = await gate_client.post(
        BASE,
        json={"name": "x", "thresholds": {}, "baseline_safety_run_id": str(uuid4())},
        headers=h,
    )
    assert missing_safety.status_code == 404
    assert missing_safety.json()["detail"] == "Baseline safety eval run not found"

    # baselines of another organization are not visible
    r = await gate_client.post(
        BASE,
        json={"name": "x", "thresholds": {}, "baseline_evaluation_run_id": foreign},
        headers=h,
    )
    assert r.status_code == 404

    bad = await gate_client.post(
        BASE,
        json={"name": "x", "thresholds": {}, "baseline_evaluation_run_id": "nope"},
        headers=h,
    )
    assert bad.status_code == 404


@pytest.mark.asyncio
async def test_gate_not_found_paths(gate_client, db_session):
    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    ghost = uuid4()
    expected = "Quality gate not found"
    for method, path, body in [
        ("patch", f"{BASE}/{ghost}", {"name": "n"}),
        ("delete", f"{BASE}/{ghost}", None),
        ("post", f"{BASE}/{ghost}/runs", {"evaluation_run_id": str(uuid4())}),
        ("get", f"{BASE}/{ghost}/runs", None),
        ("get", f"{BASE}/not-a-uuid", None),
    ]:
        kwargs = {"headers": h}
        if body is not None:
            kwargs["json"] = body
        resp = await getattr(gate_client, method)(path, **kwargs)
        assert resp.status_code == 404, (method, path)
        assert resp.json()["detail"] == expected

    for path in (
        f"{BASE}/runs/{ghost}",
        f"{BASE}/runs/{ghost}/report",
        f"{BASE}/runs/{ghost}/report/download",
    ):
        resp = await gate_client.get(path, headers=h)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Gate run not found"
    resp = await gate_client.post(
        f"{BASE}/runs/{ghost}/override", json={"reason": "long enough reason"}, headers=h
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_trigger_run_unknown_run_ids(gate_client, db_session):
    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    _, foreign_org = await base._make_org_user(db_session)
    foreign_eval = await base._seed_eval_run(db_session, foreign_org, summary={})
    gate = await _gate(db_session, user, org, {"retrieval_hit_rate_min": 0.5})

    r = await gate_client.post(
        f"{BASE}/{gate.id}/runs", json={"evaluation_run_id": str(uuid4())}, headers=h
    )
    assert r.status_code == 404 and r.json()["detail"] == "Evaluation run not found"
    r = await gate_client.post(
        f"{BASE}/{gate.id}/runs", json={"safety_eval_run_id": str(uuid4())}, headers=h
    )
    assert r.status_code == 404 and r.json()["detail"] == "Safety eval run not found"

    r = await gate_client.post(
        f"{BASE}/{gate.id}/runs", json={"evaluation_run_id": foreign_eval}, headers=h
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_safety_pass_rate_derived_from_counts(gate_client, db_session):
    """When the safety summary has no pass_rate it is derived from pass/total counts."""
    from app.domains.safety_evals.repositories.safety_evals import SafetyEvalRepository

    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    gate = await _gate(db_session, user, org, {"safety_pass_rate_min": 0.8})
    repo = SafetyEvalRepository()
    run = await repo.create_run(db_session, organization_id=org.id, suite_name="s", config={})
    await repo.update_run_status(
        db_session,
        run_id=run.id,
        status="completed",
        mark_completed=True,
        pass_count=9,
        fail_count=1,
        total_count=10,
        summary={},
    )
    await db_session.commit()

    r = await gate_client.post(
        f"{BASE}/{gate.id}/runs", json={"safety_eval_run_id": str(run.id)}, headers=h
    )
    assert r.status_code == 201, r.text
    assert r.json()["verdict"] == "passed"
    assert r.json()["passed_checks"][0]["actual"] == pytest.approx(0.9)


@pytest.mark.asyncio
async def test_baseline_regression_fails_gate_and_report(gate_client, db_session):
    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    baseline_id = await base._seed_eval_run(
        db_session, org, summary={"faithfulness_score": 0.9, "retrieval_hit_rate": 0.9}
    )
    from uuid import UUID

    gate = await _gate(
        db_session,
        user,
        org,
        {"faithfulness_score_min": 0.5, "regression_delta_max": 0.05},
        baseline_eval=UUID(baseline_id),
    )
    current_id = await base._seed_eval_run(
        db_session, org, summary={"faithfulness_score": 0.7, "retrieval_hit_rate": 0.9}
    )

    r = await gate_client.post(
        f"{BASE}/{gate.id}/runs", json={"evaluation_run_id": current_id}, headers=h
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["verdict"] == "failed"
    assert [c["metric"] for c in body["failed_checks"]] == ["regression:faithfulness_score"]
    run_id = body["gate_run_id"]

    report = await gate_client.get(f"{BASE}/runs/{run_id}/report", headers=h)
    assert report.status_code == 200, report.text
    rb = report.json()
    assert rb["ci_exit_code"] == 1
    assert rb["quality_gate_name"] == "Gate"
    assert rb["fail_count"] == len(rb["failed_checks"]) >= 1
    assert rb["total_checks"] == rb["pass_count"] + rb["fail_count"]
    deltas = {d["metric"]: d for d in rb["baseline_comparison"]}
    assert deltas["faithfulness_score"]["regressed"] is True
    assert deltas["faithfulness_score"]["delta"] == pytest.approx(-0.2)

    one = await gate_client.get(f"{BASE}/runs/{run_id}", headers=h)
    assert one.status_code == 200 and one.json()["gate_run_id"] == run_id

    listing = await gate_client.get(f"{BASE}/{gate.id}/runs", headers=h, params={"limit": 5})
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["gate_run_id"] == run_id

    dl = await gate_client.get(f"{BASE}/runs/{run_id}/report/download", headers=h)
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("application/json")
    assert dl.headers["content-disposition"] == (
        f"attachment; filename=quality-gate-{run_id[:8]}.json"
    )
    assert json.loads(dl.text)["verdict"] == "failed"

    # override once, second override and passed-verdict override conflict
    ov = await gate_client.post(
        f"{BASE}/runs/{run_id}/override",
        json={"reason": "accepted regression for release"},
        headers=h,
    )
    assert ov.status_code == 200, ov.text
    assert ov.json()["verdict"] == "overridden"
    again = await gate_client.post(
        f"{BASE}/runs/{run_id}/override",
        json={"reason": "accepted regression for release"},
        headers=h,
    )
    assert again.status_code == 409
    assert again.json()["detail"] == "Gate run is already overridden"

    # org isolation on run reads
    other_user, other_org = await base._make_org_user(db_session)
    oh = base._headers(other_user, other_org)
    for path in (f"{BASE}/runs/{run_id}", f"{BASE}/runs/{run_id}/report"):
        assert (await gate_client.get(path, headers=oh)).status_code == 404
    assert (await gate_client.get(f"{BASE}/{gate.id}/runs", headers=oh)).status_code == 404


@pytest.mark.asyncio
async def test_update_and_delete_gate_and_roles(gate_client, db_session):
    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    gate = await _gate(db_session, user, org, {"retrieval_hit_rate_min": 0.5})

    upd = await gate_client.patch(
        f"{BASE}/{gate.id}",
        json={"name": "Renamed", "thresholds": {"faithfulness_score_min": 0.7}},
        headers=h,
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "Renamed"
    assert upd.json()["thresholds"] == {"faithfulness_score_min": 0.7}

    member, _ = await base._make_org_user(db_session, OrganizationRole.member)
    # a member of a different org cannot touch this gate
    mh = base._headers(member, _)
    assert (await gate_client.delete(f"{BASE}/{gate.id}", headers=mh)).status_code == 403

    assert (await gate_client.delete(f"{BASE}/{gate.id}", headers=h)).status_code == 204
    assert (await gate_client.get(f"{BASE}/{gate.id}", headers=h)).status_code == 404
