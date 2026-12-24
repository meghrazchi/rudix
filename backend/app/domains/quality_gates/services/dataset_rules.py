"""Which evaluation runs a quality gate may evaluate (1.8.0, R18-04).

A gate reads the ``test`` split of a published dataset version. A run on a draft dataset
(``allow_draft``) or on the ``dev`` split (or on ``all``, which includes it) is for tuning
and cannot be used by a gate. Runs recorded before R18-04 carry no marker and are accepted.
"""

from __future__ import annotations

from typing import Any

from app.core.config import settings
from app.domains.evaluations.services.calibration import meets_agreement
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds

REFUSAL_DRAFT = "Evaluation run used a draft dataset; publish the dataset and run again"
REFUSAL_SPLIT = "Evaluation run did not use the test split; gates read the test split only"


REFUSAL_OUTCOME = "Evaluation run did not finish (cancelled, failed or over budget)"
REFUSAL_ERROR_RATE = "Evaluation run has too many errored items for this gate"
REFUSAL_TOO_FEW = "Evaluation run has too few scored items for this gate"
REFUSAL_JUDGE = "The run's judge is not calibrated to the agreement this gate requires"
_UNFINISHED = ("cancelled", "budget_exceeded", "failed")


def _usability_reason(
    summary: dict[str, Any], thresholds: QualityGateThresholds | None
) -> str | None:
    """R18-07: a run that measured too little, or with a judge the gate cannot trust."""
    run = summary.get("run")
    engine_v2 = run if isinstance(run, dict) and run.get("engine") == "v2" else None
    limit_rate = thresholds.max_error_rate if thresholds else None
    limit_scored = thresholds.min_scored_items if thresholds else None
    if engine_v2 is not None:
        if engine_v2.get("outcome") in _UNFINISHED:
            return REFUSAL_OUTCOME
        items = engine_v2.get("items") or {}
        scored, errored = items.get("scored", 0), items.get("errored", 0)
        if limit_rate is None:
            limit_rate = settings.evaluation_gate_max_error_rate
        if limit_scored is None:
            limit_scored = settings.evaluation_gate_min_scored_items
    else:
        scored = summary.get("question_success_count") or 0
        errored = summary.get("question_failure_count") or 0
    finished = scored + errored
    if limit_rate is not None and finished and errored / finished > limit_rate:
        return REFUSAL_ERROR_RATE
    if limit_scored is not None and scored < limit_scored:
        return REFUSAL_TOO_FEW
    if thresholds is not None and thresholds.judge_agreement_min is not None:
        judge = summary.get("judge")
        status = judge.get("calibration") if isinstance(judge, dict) else None
        if not meets_agreement(status or {}, thresholds.judge_agreement_min):
            return REFUSAL_JUDGE
    return None


def gate_refusal_reason(
    run_config: dict[str, Any], thresholds: QualityGateThresholds | None = None
) -> str | None:
    """A safe message when the run cannot be used by a gate, else None."""
    if run_config.get("dataset_draft") is True:
        return REFUSAL_DRAFT
    if run_config.get("dataset_split") in ("dev", "all"):
        return REFUSAL_SPLIT
    summary = run_config.get("metrics_summary")
    return _usability_reason(summary, thresholds) if isinstance(summary, dict) else None
