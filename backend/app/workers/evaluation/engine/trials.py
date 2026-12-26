"""Variance across the trials of a run (R18-03).

With ``trials`` above 1 every item runs several times. The summary states how much the score
of one question moved between its trials: the mean of the per-question population standard
deviation (standard library only). One trial has no variance to report.
"""

from __future__ import annotations

from statistics import fmean, pstdev
from typing import Any

from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.workers.evaluation.comparison import _derive_target_score
from app.workers.evaluation.engine.agent_summary import Row
from app.workers.evaluation.engine.finalize_metrics import metrics_of


def trials_summary(trials: int, rows: list[Row]) -> dict[str, Any]:
    out: dict[str, Any] = {"count": trials, "score_stddev": None}
    if trials < 2:
        return out
    grouped: dict[tuple[int, str], list[float]] = {}
    for target, question_id, status, details in rows:
        metrics = metrics_of(details) if status == ItemStatus.scored.value else None
        score = _derive_target_score(metrics.as_dict()) if metrics is not None else None
        if score is not None:
            grouped.setdefault((target, str(question_id)), []).append(score)
    spreads = [pstdev(values) for values in grouped.values() if len(values) >= 2]
    if spreads:
        out["score_stddev"] = round(fmean(spreads), 4)
    return out
