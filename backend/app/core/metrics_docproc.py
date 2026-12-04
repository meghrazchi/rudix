"""Prometheus metrics of the docproc engine switch (R15-03).

Uses the shared ``registry`` of ``app.core.metrics``. Labels are fixed names (stage,
reason, outcome, operation), never request, organization, or document data.
"""

from __future__ import annotations

import logging

from prometheus_client import Counter

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger(__name__)

# The engine-switch stages (``app.workers.ingestion.engines.EngineStage``; a test keeps the two
# in step). Listed here because ``engines`` imports this module.
DOCPROC_STAGES: tuple[str, ...] = ("ocr", "pdf", "chunk", "clean")

# stage: ocr, pdf, chunk, clean. reason: see ``app.workers.ingestion.engines.FallbackReason``.
DOCPROC_FALLBACK_TOTAL = Counter(
    "rudix_docproc_fallback_total",
    "Ingestion stages set to the rust engine that ran the Python path instead, by reason",
    ["stage", "reason"],
    registry=registry,
)
# R15-08: stage runs on the rust engine that docproc's result served (the denominator of the
# fallback rate; a fallback or a permanent error is counted by the two counters above).
DOCPROC_RUST_TOTAL = Counter(
    "rudix_docproc_rust_total",
    "Ingestion stages on the rust engine served by the docproc result, by stage",
    ["stage"],
    registry=registry,
)
# outcome: match, mismatch, or the fallback reason of a failed docproc call.
DOCPROC_SHADOW_TOTAL = Counter(
    "rudix_docproc_shadow_total",
    "Shadow comparisons of docproc against the Python path, by stage and outcome",
    ["stage", "outcome"],
    registry=registry,
)
# field: the fingerprint field (a count or a hash name) that differed.
DOCPROC_SHADOW_DIFF_FIELDS_TOTAL = Counter(
    "rudix_docproc_shadow_diff_fields_total",
    "Fingerprint fields that differed between docproc and Python, by stage and field",
    ["stage", "field"],
    registry=registry,
)
# reason: the docproc error reason a stage turned into its own permanent error
# (pdf: pdf_encrypted).
DOCPROC_PERMANENT_TOTAL = Counter(
    "rudix_docproc_permanent_total",
    "Ingestion stages on the rust engine that docproc ended with a permanent error, by reason",
    ["stage", "reason"],
    registry=registry,
)
# outcome: ok, retry, error (after retries), circuit_open.
DOCPROC_CLIENT_CALLS_TOTAL = Counter(
    "rudix_docproc_client_calls_total",
    "docproc HTTP attempts made by the backend client, by operation and outcome",
    ["operation", "outcome"],
    registry=registry,
)


def prime_docproc_metrics() -> None:
    """Create the shadow and rust series at 0 for every stage (R15-08).

    A labelled counter has no series until its first increment, and ``increase()`` over a
    window does not count the increment that creates a series. Without this, the first
    mismatch on each freshly started worker would be invisible to the rollout gate.
    """
    for stage in DOCPROC_STAGES:
        DOCPROC_RUST_TOTAL.labels(stage=stage)
        for outcome in ("match", "mismatch"):
            DOCPROC_SHADOW_TOTAL.labels(stage=stage, outcome=outcome)


prime_docproc_metrics()


def _inc(counter: Counter, **labels: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        counter.labels(**labels).inc()
    except Exception as exc:
        logger.debug("metrics.docproc_counter_failed: %s", exc)


def record_docproc_fallback(stage: str, reason: str) -> None:
    _inc(DOCPROC_FALLBACK_TOTAL, stage=stage, reason=reason)


def record_docproc_rust(stage: str) -> None:
    _inc(DOCPROC_RUST_TOTAL, stage=stage)


def record_docproc_permanent(stage: str, reason: str) -> None:
    _inc(DOCPROC_PERMANENT_TOTAL, stage=stage, reason=reason)


def record_docproc_shadow(stage: str, outcome: str, differing: list[str]) -> None:
    _inc(DOCPROC_SHADOW_TOTAL, stage=stage, outcome=outcome)
    for name in differing:
        _inc(DOCPROC_SHADOW_DIFF_FIELDS_TOTAL, stage=stage, field=name)


def record_docproc_client_call(operation: str, outcome: str) -> None:
    _inc(DOCPROC_CLIENT_CALLS_TOTAL, operation=operation, outcome=outcome)
