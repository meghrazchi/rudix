"""Read the stored metrics of a run item (R18-02)."""

from __future__ import annotations

from dataclasses import fields
from typing import Any

from app.domains.evaluations.services.evaluation_metrics_service import (
    EvaluationQuestionMetrics,
)

_METRIC_FIELDS = {field.name for field in fields(EvaluationQuestionMetrics)}


def metrics_of(details: dict[str, Any] | None) -> EvaluationQuestionMetrics | None:
    raw = details.get("metrics") if isinstance(details, dict) else None
    if not isinstance(raw, dict):
        return None
    try:
        return EvaluationQuestionMetrics(**{k: v for k, v in raw.items() if k in _METRIC_FIELDS})
    except TypeError:
        return None
