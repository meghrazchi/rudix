"""The metric report of a target on engine v2 (R18-05).

Per item: ``item_record`` stores the item's metric record with its result. At finalize:
``target_report`` rebuilds the report from the stored items and the pinned questions, so the
summary of a resumed run equals the one of an uninterrupted run. Agent-task items carry no
record, so those runs get no report.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.config import settings
from app.domains.evaluations.metrics.aggregate import QuestionUnit
from app.domains.evaluations.metrics.bootstrap import StatsConfig
from app.domains.evaluations.metrics.item import RECORD_KEY, build_item_record
from app.domains.evaluations.metrics.report import build_report
from app.domains.evaluations.question_rules import (
    effective_behavior,
    effective_sources,
    effective_weight,
)
from app.models.document import Document
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import EvaluationQuestion
from app.workers.evaluation.engine.agent_summary import Row

UNSPECIFIED = "unspecified"
UNKNOWN_DOCUMENT_TYPE = "unknown"


def stats_config() -> StatsConfig:
    return StatsConfig(
        resamples=settings.evaluation_bootstrap_resamples,
        level=settings.evaluation_confidence_level,
        seed=settings.evaluation_bootstrap_seed,
    )


def item_record(
    question: EvaluationQuestion, *, answer: str, details: dict[str, Any], latency_ms: float | None
) -> dict[str, Any]:
    return build_item_record(
        question,
        answer=answer,
        details=details,
        latency_ms=latency_ms,
        k=settings.evaluation_metrics_k,
        support_threshold=settings.evaluation_claim_support_threshold,
    )


def _tags(question: EvaluationQuestion) -> list[str]:
    raw = (question.metadata_json or {}).get("tags")
    if not isinstance(raw, list):
        return []
    return sorted({tag.strip() for tag in raw if isinstance(tag, str) and tag.strip()})


def _dimensions(
    question: EvaluationQuestion, documents_by_id: dict[UUID, Document]
) -> dict[str, list[str]]:
    first = next((s.document_id for s in effective_sources(question) if s.document_id), None)
    document = documents_by_id.get(first) if first is not None else None
    return {
        "tag": _tags(question),
        "language": [question.question_language or UNSPECIFIED],
        "document_type": [document.file_type if document is not None else UNKNOWN_DOCUMENT_TYPE],
        "difficulty": [question.difficulty or UNSPECIFIED],
        "expected_behavior": [effective_behavior(question)],
    }


def target_report(
    ctx_questions: list[EvaluationQuestion],
    reference_missing_ids: frozenset[UUID],
    documents_by_id: dict[UUID, Document],
    rows: list[Row],
    *,
    trials: int,
) -> dict[str, Any] | None:
    """The report of one target's items; ``None`` when no scored item has a metric record."""
    by_id = {question.id: question for question in ctx_questions}
    units: dict[UUID, QuestionUnit] = {}
    has_record = False
    for _target, question_id, status, details in rows:
        question = by_id.get(question_id)
        unit = units.get(question_id)
        if unit is None:
            unit = QuestionUnit(
                question_id=str(question_id),
                weight=effective_weight(question) if question is not None else 1.0,
                dimensions=_dimensions(question, documents_by_id) if question is not None else {},
            )
            units[question_id] = unit
        if status == ItemStatus.scored.value:
            record = details.get(RECORD_KEY) if isinstance(details, dict) else None
            if isinstance(record, dict):
                unit.records.append(record)
                has_record = True
        elif status == ItemStatus.errored.value:
            unit.errored += 1
        elif status == ItemStatus.skipped.value:
            if question_id in reference_missing_ids:
                unit.reference_missing += 1
            else:
                unit.skipped += 1
    if not has_record:
        return None
    return build_report(
        list(units.values()), k=settings.evaluation_metrics_k, config=stats_config(), trials=trials
    )
