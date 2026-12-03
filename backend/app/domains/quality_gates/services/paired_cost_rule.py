"""Paired cost/accuracy rule of a quality gate (1.2.0, R12-11).

A cheaper pipeline is only accepted when it is not less accurate: when the evaluated run's
cost per question dropped against the gate's baseline run (the tokens per question when
either run has no cost), faithfulness, citation accuracy, and refusal accuracy may each drop
by at most ``paired_accuracy_tolerance``. When the cost did not drop, the rule adds no check
(``regression_delta_max`` still guards accuracy). A metric the baseline has but the run does
not report fails its check; a metric the baseline lacks is skipped.
"""

from __future__ import annotations

from app.domains.quality_gates.schemas.quality_gates import GateCheckResult, QualityGateThresholds

_ACCURACY_METRICS: list[tuple[str, tuple[str, ...], str]] = [
    ("faithfulness_score", ("faithfulness_score",), "Faithfulness Score"),
    ("citation_accuracy_score", ("citation_accuracy_score",), "Citation Accuracy"),
    # Runs before 1.2.0 report ``refusal_accuracy`` only.
    ("refusal_accuracy_score", ("refusal_accuracy_score", "refusal_accuracy"), "Refusal Accuracy"),
]
_COST_METRICS = ("cost_usd_per_question", "tokens_per_question")


def _number(summary: dict, keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = summary.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def _cost_dropped(current: dict, baseline: dict) -> tuple[str, float, float] | None:
    """The first cost metric both runs report, when it dropped; else ``None``."""
    for key in _COST_METRICS:
        now = _number(current, (key,))
        before = _number(baseline, (key,))
        if now is None or before is None or (key == "cost_usd_per_question" and before == 0):
            continue
        return (key, now, before) if now < before else None
    return None


def evaluate_paired_cost_rule(
    thresholds: QualityGateThresholds,
    evaluation_summary: dict | None,
    baseline_summary: dict | None,
) -> tuple[list[GateCheckResult], list[GateCheckResult]]:
    """``(passed_checks, failed_checks)`` of the paired rule (both empty when it is off)."""
    tolerance = thresholds.paired_accuracy_tolerance
    if tolerance is None or evaluation_summary is None or baseline_summary is None:
        return [], []
    dropped = _cost_dropped(evaluation_summary, baseline_summary)
    if dropped is None:
        return [], []
    cost_key, cost_now, cost_before = dropped
    passed: list[GateCheckResult] = []
    failed: list[GateCheckResult] = []
    for metric, keys, label in _ACCURACY_METRICS:
        before = _number(baseline_summary, keys)
        if before is None:
            continue
        now = _number(evaluation_summary, keys)
        delta = now - before if now is not None else None
        ok = delta is not None and delta >= -tolerance
        detail = None
        if not ok:
            detail = f"{cost_key} dropped {cost_before:.4f} -> {cost_now:.4f} while {metric} " + (
                f"dropped {abs(delta):.4f} (max {tolerance:.4f})"
                if delta is not None
                else "is not available in the evaluation summary"
            )
        check = GateCheckResult(
            metric=f"paired:{metric}",
            label=f"Paired cost rule: {label}",
            threshold=-tolerance,
            actual=delta,
            passed=ok,
            detail=detail,
        )
        (passed if ok else failed).append(check)
    return passed, failed
