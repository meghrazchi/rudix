"""Document indexing metrics of staged ingestion (0.9.0, D1; 0.8.0 open point).

Before 0.9.0 nothing called ``record_document_indexing_job``, so the indexing histogram, the
ingestion SLO rules, and ``RudixDocumentIndexingFailureRateHigh`` had no data. Now:

- each completed stage run observes ``rudix_document_indexing_duration_seconds{stage=<name>}``
  (the stage runner; a skipped or failed stage observes nothing, so a retried stage counts
  once, when it completes);
- the transition to ``indexed`` (finalize, only in the delivery whose commit wrote it)
  counts ``rudix_document_indexing_jobs_total{status="success"}`` and observes
  ``stage="total"`` (queued to indexed: upload time for a first run, claim time for a
  reindex) and the chunk count by strategy;
- a terminal failure that moves the document to ``failed`` counts
  ``status="failed"``; a repeated failure report of an already failed document does not.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.core.metrics import observe_document_indexing_stage, record_document_indexing_job

TOTAL_STAGE = "total"
SUCCESS = "success"
FAILED = "failed"
UNKNOWN_FILE_TYPE = "unknown"
PROCESS_TASK_TYPE = "document.process"
REINDEX_TASK_TYPE = "document.reindex"


def task_type_for(mode: str | None, task_name: str | None) -> str:
    """``document.reindex`` for reindex runs (chain ``mode`` or the task name), else process."""
    if mode == "reindex" or (task_name is not None and "reindex" in task_name):
        return REINDEX_TASK_TYPE
    return PROCESS_TASK_TYPE


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def queued_at(document: Any, task_type: str) -> datetime | None:
    """When the run was queued: the claim time of a reindex, otherwise the upload time."""
    if task_type == REINDEX_TASK_TYPE:
        started = getattr(document, "processing_started_at", None)
        if isinstance(started, datetime):
            return started
    created = getattr(document, "created_at", None)
    return created if isinstance(created, datetime) else None


def observe_stage(*, stage: str, file_type: str | None, seconds: float) -> None:
    observe_document_indexing_stage(
        stage=stage, file_type=file_type or UNKNOWN_FILE_TYPE, seconds=seconds
    )


def record_indexed(
    *,
    task_type: str,
    file_type: str | None,
    started_at: datetime | None,
    chunk_metrics: dict[str, Any] | None,
    now: datetime | None = None,
) -> None:
    """The document moved to ``indexed`` in this delivery (call once, after the commit)."""
    duration: float | None = None
    if started_at is not None:
        current = now or datetime.now(tz=UTC)
        duration = max((current - _aware(started_at)).total_seconds(), 0.0)
    chunk = chunk_metrics or {}
    chunk_count = chunk.get("chunk_count")
    strategy = chunk.get("strategy_name")
    record_document_indexing_job(
        task_type=task_type,
        file_type=file_type or UNKNOWN_FILE_TYPE,
        status=SUCCESS,
        duration_seconds=duration,
        stage=TOTAL_STAGE if duration is not None else None,
        chunk_count=int(chunk_count) if isinstance(chunk_count, int | float) else None,
        strategy=str(strategy) if strategy else None,
    )


def record_terminal_failure(*, task_type: str, file_type: str | None) -> None:
    """The document moved to ``failed`` (terminal) in this delivery."""
    record_document_indexing_job(
        task_type=task_type, file_type=file_type or UNKNOWN_FILE_TYPE, status=FAILED
    )
