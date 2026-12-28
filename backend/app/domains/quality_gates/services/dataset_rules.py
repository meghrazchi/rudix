"""Which evaluation runs a quality gate may evaluate (1.8.0, R18-04).

A gate reads the ``test`` split of a published dataset version. A run on a draft dataset
(``allow_draft``) or on the ``dev`` split (or on ``all``, which includes it) is for tuning
and cannot be used by a gate. Runs recorded before R18-04 carry no marker and are accepted.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.config import settings
from app.domains.evaluations.judge import METRIC_FAITHFULNESS, METRIC_RELEVANCE
from app.domains.evaluations.services.calibration import meets_agreement
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds

REFUSAL_DRAFT = "Evaluation run used a draft dataset; publish the dataset and run again"
REFUSAL_SPLIT = "Evaluation run did not use the test split; gates read the test split only"


REFUSAL_OUTCOME = "Evaluation run did not finish (cancelled, failed or over budget)"
REFUSAL_ERROR_RATE = "Evaluation run has too many errored items for this gate"
REFUSAL_TOO_FEW = "Evaluation run has too few scored items for this gate"
REFUSAL_JUDGE = "The run's judge is not calibrated to the agreement this gate requires"
REFUSAL_SKIPPED = "Evaluation run skipped items and covers only part of the dataset"
_UNFINISHED = ("cancelled", "budget_exceeded", "failed")


# Gate thresholds that read a judged metric, with the judge's name for it.
_JUDGED_THRESHOLDS = (
    ("faithfulness_score_min", METRIC_FAITHFULNESS),
    ("answer_relevance_score_min", METRIC_RELEVANCE),
)


def judged_metrics_of(thresholds: QualityGateThresholds | None) -> tuple[str, ...]:
    if thresholds is None:
        return ()
    return tuple(
        metric for name, metric in _JUDGED_THRESHOLDS if getattr(thresholds, name) is not None
    )


def _sets_a_limit(thresholds: QualityGateThresholds | None) -> bool:
    return thresholds is not None and any(
        value is not None
        for value in (
            thresholds.max_error_rate,
            thresholds.min_scored_items,
            thresholds.judge_agreement_min,
        )
    )


def _count_reason(scored: int, errored: int, rate: float | None, minimum: int | None) -> str | None:
    finished = scored + errored
    if rate is not None and finished and errored / finished > rate:
        return REFUSAL_ERROR_RATE
    if minimum is not None and scored < minimum:
        return REFUSAL_TOO_FEW
    return None


def _judged_reason(
    judge: dict[str, Any], used: tuple[str, ...], rate: float, minimum: int
) -> str | None:
    """A gate on a judged metric needs enough items the judge actually scored."""
    per_metric = judge.get("metrics")
    errors = judge.get("items_with_judge_error", 0)
    fallback = {"scored": judge.get("items_judged", 0) - errors, "errored": errors}
    for metric in used:
        counts = per_metric.get(metric, {}) if isinstance(per_metric, dict) else fallback
        reason = _count_reason(counts.get("scored", 0), counts.get("errored", 0), rate, minimum)
        if reason is not None:
            return reason
    return None


def unmeasured_items(run: Mapping[str, Any]) -> int:
    """Items of a stored run summary that were skipped for any reason but a gone reference."""
    items = run.get("items") or {}
    return max(0, int(items.get("skipped", 0)) - int(items.get("reference_missing", 0)))


def gate_refusal_reason(
    run_config: dict[str, Any],
    thresholds: QualityGateThresholds | None = None,
    *,
    status: str,
    outcome: str | None = None,
    calibration: Mapping[str, Any] | None = None,
) -> str | None:
    """A safe message when the run cannot be used by a gate, else None.

    ``calibration`` is the judge's calibration status read now; without it no judge counts
    as calibrated."""
    if run_config.get("dataset_draft") is True:
        return REFUSAL_DRAFT
    if run_config.get("dataset_split") in ("dev", "all"):
        return REFUSAL_SPLIT
    summary = run_config.get("metrics_summary")
    summary = summary if isinstance(summary, dict) else None
    run = (summary or {}).get("run")
    run = run if isinstance(run, dict) else {}
    engine_v2 = run_config.get("run_engine") == "v2" or run.get("engine") == "v2"
    finished = status == "completed" and summary is not None
    if not finished:
        # An older run without limits is judged as before (its thresholds fail on no data).
        return REFUSAL_OUTCOME if engine_v2 or _sets_a_limit(thresholds) else None
    assert summary is not None
    if (outcome or run.get("outcome")) in _UNFINISHED:
        return REFUSAL_OUTCOME
    limit_rate = thresholds.max_error_rate if thresholds else None
    limit_scored = thresholds.min_scored_items if thresholds else None
    if unmeasured_items(run):
        return REFUSAL_SKIPPED
    if engine_v2:
        items = run.get("items") or {}
        scored, errored = items.get("scored", 0), items.get("errored", 0)
        if limit_rate is None:
            limit_rate = settings.evaluation_gate_max_error_rate
        if limit_scored is None:
            limit_scored = settings.evaluation_gate_min_scored_items
    else:
        scored = summary.get("question_success_count") or 0
        errored = summary.get("question_failure_count") or 0
    reason = _count_reason(scored, errored, limit_rate, limit_scored)
    if reason is not None:
        return reason
    judge = summary.get("judge")
    used = judged_metrics_of(thresholds)
    if engine_v2 and used and isinstance(judge, dict):
        assert limit_rate is not None and limit_scored is not None
        reason = _judged_reason(judge, used, limit_rate, limit_scored)
        if reason is not None:
            return reason
    if thresholds is not None and thresholds.judge_agreement_min is not None:
        if not meets_agreement(calibration or {}, thresholds.judge_agreement_min, used):
            return REFUSAL_JUDGE
    return None
