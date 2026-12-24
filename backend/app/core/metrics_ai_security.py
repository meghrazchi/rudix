"""Prometheus metrics of AI Protect (1.9.0).

Labels are fixed words (surface, kind, outcome, detector, severity), never organization,
user, document, or tool identifiers.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge

from app.core.metrics import is_metrics_enabled, registry

ACTIVITY_EVENTS_TOTAL = Counter(
    "rudix_ai_activity_events_total",
    "Activity events stored, by surface and kind",
    ["surface", "kind"],
    registry=registry,
)
ACTIVITY_EMIT_FAILURES_TOTAL = Counter(
    "rudix_ai_activity_emit_failures_total",
    "Activity events that could not be recorded; the user action went on (by source)",
    ["source"],
    registry=registry,
)
ACTIVITY_INGEST_TOTAL = Counter(
    "rudix_ai_activity_ingest_total",
    "Activity payloads taken from the outbox, by outcome (stored, duplicate, rejected)",
    ["outcome"],
    registry=registry,
)
DETECTION_LAG_SECONDS = Gauge(
    "rudix_ai_security_lag_seconds",
    "Age of the oldest activity that is not evaluated yet, 0 when none waits",
    registry=registry,
    multiprocess_mode="mostrecent",
)
EVALUATED_EVENTS_TOTAL = Counter(
    "rudix_ai_security_events_evaluated_total",
    "Activity events evaluated against the detection policies",
    registry=registry,
)
DETECTOR_ERRORS_TOTAL = Counter(
    "rudix_ai_security_detector_errors_total",
    "Detector evaluations that failed and were skipped, by detector",
    ["detector"],
    registry=registry,
)
ISSUES_TOTAL = Counter(
    "rudix_ai_security_issues_total",
    "Issues opened or updated, by detector and severity",
    ["detector", "severity", "change"],
    registry=registry,
)
RETENTION_ROWS_TOTAL = Counter(
    "rudix_ai_security_retention_rows_total",
    "Rows removed by AI Protect retention, by record type",
    ["record"],
    registry=registry,
)


def count(counter: Counter, amount: int = 1, **labels: str) -> None:
    if amount > 0 and is_metrics_enabled():
        (counter.labels(**labels) if labels else counter).inc(amount)


def set_lag(seconds: float) -> None:
    if is_metrics_enabled():
        DETECTION_LAG_SECONDS.set(max(seconds, 0.0))


# A series that starts at 0 lets ``increase()`` see the first failure of a process.
for _source in ("chat", "agent_tool", "bot", "share", "webhook", "mcp"):
    ACTIVITY_EMIT_FAILURES_TOTAL.labels(source=_source)
for _outcome in ("stored", "duplicate", "rejected"):
    ACTIVITY_INGEST_TOTAL.labels(outcome=_outcome)
