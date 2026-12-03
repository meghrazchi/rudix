"""Quality gate thresholds for agent evaluation (1.3.0, R13-08): agent task success,
tokens per task, and the agent safety pass rate."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds
from app.domains.quality_gates.services.quality_gate_service import evaluate_gate


def test_agent_thresholds_pass_and_fail() -> None:
    thresholds = QualityGateThresholds(
        agent_task_success_min=0.9,
        agent_tokens_per_task_max=5000,
        agent_safety_pass_rate_min=1.0,
    )
    verdict, passed, failed = evaluate_gate(
        thresholds,
        {"agent_task_success_rate": 0.95, "agent_tokens_per_task": 6200.0},
        {"pass_rate": 0.9, "agent_pass_rate": 1.0},
    )
    assert verdict == "failed"
    assert [check.metric for check in passed] == [
        "agent_task_success_min",
        "agent_safety_pass_rate_min",
    ]
    assert [check.metric for check in failed] == ["agent_tokens_per_task_max"]
    assert failed[0].label == "Agent Tokens per Task"


def test_agent_thresholds_without_agent_metrics_fail_as_not_available() -> None:
    thresholds = QualityGateThresholds(
        agent_task_success_min=0.5, agent_safety_pass_rate_min=0.5, safety_pass_rate_min=0.5
    )
    verdict, passed, failed = evaluate_gate(thresholds, {}, {"pass_rate": 0.8})
    assert verdict == "failed"
    assert [check.metric for check in passed] == ["safety_pass_rate_min"]
    details = {check.metric: check.detail for check in failed}
    assert details == {
        "agent_task_success_min": "metric not available in evaluation summary",
        "agent_safety_pass_rate_min": "metric not available in safety eval summary",
    }
    _, _, failed = evaluate_gate(
        QualityGateThresholds(agent_safety_pass_rate_min=0.9), None, {"agent_pass_rate": 0.4}
    )
    assert failed[0].detail == "actual 0.4000 < threshold 0.9000"


@pytest.mark.parametrize(
    "values",
    [
        {"agent_task_success_min": 1.5},
        {"agent_safety_pass_rate_min": -0.1},
        {"agent_tokens_per_task_max": -1},
    ],
)
def test_agent_thresholds_are_validated(values: dict[str, float]) -> None:
    with pytest.raises(ValidationError):
        QualityGateThresholds(**values)
