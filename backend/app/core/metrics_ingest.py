"""Prometheus metrics of ingestion throughput (page workers, fast lane, embedding limit).

Labels are fixed names, never organization, user, or document data.
"""

from __future__ import annotations

import logging

from prometheus_client import Counter

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger(__name__)

# kind: ocr, pdf. path: parallel (page worker processes) or in_process.
INGEST_PAGES_TOTAL = Counter(
    "rudix_ingest_pages_total",
    "Pages recognized or extracted by the Python engines, by kind and path",
    ["kind", "path"],
    registry=registry,
)
# reason: crashed, timed_out (a page over its limit), unavailable (no process could start),
# open_failed (the user's file cannot be read).
INGEST_PAGE_WORKER_LOST_TOTAL = Counter(
    "rudix_ingest_page_worker_lost_total",
    "Page worker processes that ended before answering, by kind and reason",
    ["kind", "reason"],
    registry=registry,
)
for _kind in ("ocr", "pdf"):
    for _reason in ("crashed", "timed_out", "unavailable", "open_failed"):
        # Exported as 0 from the start, so an alert sees the first event as an increase.
        INGEST_PAGE_WORKER_LOST_TOTAL.labels(kind=_kind, reason=_reason)
# reason: crashed (the stage failed and is retried), timed_out (stored as a failed page,
# only with a page time limit).
INGEST_PAGES_LOST_TOTAL = Counter(
    "rudix_ingest_pages_lost_total",
    "Pages whose process ended twice or passed the page time limit, by kind and reason",
    ["kind", "reason"],
    registry=registry,
)
for _kind in ("ocr", "pdf"):
    for _reason in ("crashed", "timed_out"):
        INGEST_PAGES_LOST_TOTAL.labels(kind=_kind, reason=_reason)
# path: continued (same message) or published (own message).
INGEST_STAGE_HANDOFFS_TOTAL = Counter(
    "rudix_ingest_stage_handoffs_total",
    "Hand-offs between ingestion stages by next stage and path",
    ["stage", "path"],
    registry=registry,
)
EMBEDDING_RATE_LIMITED_TOTAL = Counter(
    "rudix_embedding_rate_limited_total",
    "Document embedding requests the provider refused with a rate limit",
    registry=registry,
)


def _inc(counter: Counter, amount: int = 1, **labels: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        (counter.labels(**labels) if labels else counter).inc(amount)
    except Exception as exc:
        logger.debug("metrics.ingest_counter_failed: %s", exc)


def record_ingest_pages(kind: str, path: str, pages: int) -> None:
    if pages > 0:
        _inc(INGEST_PAGES_TOTAL, pages, kind=kind, path=path)


def record_page_worker_lost(kind: str, reason: str) -> None:
    _inc(INGEST_PAGE_WORKER_LOST_TOTAL, kind=kind, reason=reason)


def record_page_lost(kind: str, reason: str) -> None:
    _inc(INGEST_PAGES_LOST_TOTAL, kind=kind, reason=reason)


def record_stage_handoff(stage: str, path: str) -> None:
    _inc(INGEST_STAGE_HANDOFFS_TOTAL, stage=stage, path=path)


def record_embedding_rate_limited() -> None:
    _inc(EMBEDDING_RATE_LIMITED_TOTAL)
