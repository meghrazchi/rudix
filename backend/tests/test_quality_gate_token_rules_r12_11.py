"""Quality gate token budgets and the paired cost/accuracy rule (1.2.0, R12-11), and the
token metrics of the A/B comparison."""

from __future__ import annotations

from uuid import UUID

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.domains.ab_testing.services.ab_testing_service import compute_variant_deltas
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds
from app.domains.quality_gates.services.paired_cost_rule import evaluate_paired_cost_rule
from app.domains.quality_gates.services.quality_gate_service import evaluate_gate
from tests import test_quality_gate_f149 as base
from tests.test_quality_gates_api_cov import BASE, _gate

gate_client = base.gate_client

BASELINE = {
    "cost_usd_per_question": 0.02,
    "tokens_per_question": 4000.0,
    "faithfulness_score": 0.9,
    "citation_accuracy_score": 0.9,
    "refusal_accuracy": 1.0,
}


def _thresholds(**values: float) -> QualityGateThresholds:
    return QualityGateThresholds(**values)


def test_token_and_call_budgets() -> None:
    thresholds = _thresholds(tokens_per_question_max=3000, llm_calls_per_question_max=4)
    verdict, passed, failed = evaluate_gate(
        thresholds, {"tokens_per_question": 2500.0, "llm_calls_per_question": 5.0}, None
    )
    assert verdict == "failed"
    assert [check.metric for check in passed] == ["tokens_per_question_max"]
    assert [check.metric for check in failed] == ["llm_calls_per_question_max"]
    # A legacy run reports no calls: the budget fails as not available.
    _, _, failed = evaluate_gate(thresholds, {"tokens_per_question": 10.0}, None)
    assert failed[0].detail == "metric not available in evaluation summary"


def test_paired_rule_off_or_without_a_cost_drop() -> None:
    current = {**BASELINE, "faithfulness_score": 0.5}
    assert evaluate_paired_cost_rule(_thresholds(), current, BASELINE) == ([], [])
    on = _thresholds(paired_accuracy_tolerance=0.02)
    assert evaluate_paired_cost_rule(on, None, BASELINE) == ([], [])
    assert evaluate_paired_cost_rule(on, current, None) == ([], [])
    # The cost did not drop: regression_delta_max guards accuracy, not this rule.
    assert evaluate_paired_cost_rule(on, current, BASELINE) == ([], [])
    # No comparable cost metric.
    assert evaluate_paired_cost_rule(on, {"faithfulness_score": 0.1}, {"x": 1}) == ([], [])


def test_paired_rule_passes_and_fails_per_metric() -> None:
    on = _thresholds(paired_accuracy_tolerance=0.02)
    current = {
        "cost_usd_per_question": 0.01,
        "faithfulness_score": 0.89,  # within tolerance
        "citation_accuracy_score": 0.8,  # dropped too far
        # refusal accuracy missing in the current run, present in the baseline
    }
    passed, failed = evaluate_paired_cost_rule(on, current, BASELINE)
    assert [check.metric for check in passed] == ["paired:faithfulness_score"]
    assert [check.metric for check in failed] == [
        "paired:citation_accuracy_score",
        "paired:refusal_accuracy_score",
    ]
    assert failed[0].actual == pytest.approx(-0.1)
    assert "cost_usd_per_question dropped 0.0200 -> 0.0100" in (failed[0].detail or "")
    assert failed[1].actual is None
    assert "not available" in (failed[1].detail or "")


def test_paired_rule_falls_back_to_tokens_and_skips_missing_baselines() -> None:
    on = _thresholds(paired_accuracy_tolerance=0.0)
    baseline = {"cost_usd_per_question": 0, "tokens_per_question": 4000, "faithfulness_score": 0.9}
    current = {"cost_usd_per_question": 0, "tokens_per_question": 2000, "faithfulness_score": 0.9}
    passed, failed = evaluate_paired_cost_rule(on, current, baseline)
    assert [check.metric for check in passed] == ["paired:faithfulness_score"]
    assert failed == []


def test_ab_comparison_reports_token_metrics() -> None:
    deltas = {
        delta.metric: delta
        for delta in compute_variant_deltas(
            {"tokens_per_question": 4000.0, "llm_calls_per_question": 5.0, "repair_rate": 0.1},
            {"tokens_per_question": 2000.0, "llm_calls_per_question": 3.0, "repair_rate": 0.2},
        )
    }
    assert deltas["tokens_per_question"].improved is True
    assert deltas["llm_calls_per_question"].delta == -2.0
    assert deltas["repair_rate"].improved is False


@pytest.mark.asyncio
async def test_gate_run_applies_the_paired_rule(gate_client, db_session) -> None:  # type: ignore[no-untyped-def]
    user, org = await base._make_org_user(db_session)
    headers = base._headers(user, org)
    baseline_id = await base._seed_eval_run(db_session, org, summary=BASELINE)
    gate = await _gate(
        db_session,
        user,
        org,
        {"paired_accuracy_tolerance": 0.05, "tokens_per_question_max": 3000},
        baseline_eval=UUID(baseline_id),
    )
    current_id = await base._seed_eval_run(
        db_session,
        org,
        summary={
            **BASELINE,
            "cost_usd_per_question": 0.01,
            "tokens_per_question": 2000.0,
            "faithfulness_score": 0.7,
        },
    )

    response = await gate_client.post(
        f"{BASE}/{gate.id}/runs", json={"evaluation_run_id": current_id}, headers=headers
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["verdict"] == "failed"
    assert [check["metric"] for check in body["failed_checks"]] == ["paired:faithfulness_score"]
    assert {check["metric"] for check in body["passed_checks"]} == {
        "tokens_per_question_max",
        "paired:citation_accuracy_score",
        "paired:refusal_accuracy_score",
    }


@pytest.mark.asyncio
async def test_gate_run_cannot_read_another_organizations_run(gate_client, db_session) -> None:  # type: ignore[no-untyped-def]
    user, org = await base._make_org_user(db_session)
    _other_user, other_org = await base._make_org_user(db_session)
    other_run = await base._seed_eval_run(db_session, other_org, summary=BASELINE)
    gate = await _gate(db_session, user, org, {"tokens_per_question_max": 3000})

    response = await gate_client.post(
        f"{BASE}/{gate.id}/runs",
        json={"evaluation_run_id": other_run},
        headers=base._headers(user, org),
    )

    assert response.status_code == 404
