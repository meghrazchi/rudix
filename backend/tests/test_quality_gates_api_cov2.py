from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.domains.quality_gates.repositories.quality_gates import QualityGateRepository
from app.interfaces.http import quality_gates as gates_http
from tests import test_quality_gate_f149 as base
from tests.test_quality_gates_api_cov import BASE, _gate

gate_client = base.gate_client


@pytest.mark.asyncio
async def test_patch_gate_updates_description(gate_client, db_session):
    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    gate = await _gate(db_session, user, org, {"faithfulness_score_min": 0.5})

    resp = await gate_client.patch(
        f"{BASE}/{gate.id}", json={"description": "Nightly release gate"}, headers=h
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["description"] == "Nightly release gate"
    assert resp.json()["thresholds"] == {"faithfulness_score_min": 0.5}


@pytest.mark.asyncio
async def test_update_gate_sets_and_clears_baselines(db_session):
    user, org = await base._make_org_user(db_session)
    gate = await _gate(db_session, user, org, {})
    repo = QualityGateRepository()
    eval_id, safety_id = uuid4(), uuid4()

    await repo.update_gate(
        db_session,
        gate,
        baseline_evaluation_run_id=eval_id,
        baseline_safety_run_id=safety_id,
    )
    assert (gate.baseline_evaluation_run_id, gate.baseline_safety_run_id) == (eval_id, safety_id)
    # an explicit None clears a baseline, while omitting the argument leaves it untouched
    await repo.update_gate(db_session, gate, baseline_evaluation_run_id=None)
    assert gate.baseline_evaluation_run_id is None
    assert gate.baseline_safety_run_id == safety_id


@pytest.mark.asyncio
async def test_report_is_404_when_the_gate_disappears_after_the_run_lookup(
    gate_client, db_session, monkeypatch
):
    user, org = await base._make_org_user(db_session)
    h = base._headers(user, org)
    gate = await _gate(db_session, user, org, {})
    run = await QualityGateRepository().create_gate_run(
        db_session,
        quality_gate_id=gate.id,
        evaluation_run_id=None,
        safety_eval_run_id=None,
        verdict="passed",
        report={},
        triggered_by_id=user.id,
    )
    await db_session.commit()

    async def vanished(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(gates_http._gate_repo, "get_gate", vanished)
    resp = await gate_client.get(f"{BASE}/runs/{run.id}/report", headers=h)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Quality gate not found"
