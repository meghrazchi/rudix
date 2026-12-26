"""Prometheus metrics of AI Protect (1.9.0).

Labels are fixed words (surface, kind, outcome, detector, severity), never organization,
user, document, or tool identifiers.
"""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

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
ISSUE_ERRORS_TOTAL = Counter(
    "rudix_ai_security_issue_errors_total",
    "Matches whose issue could not be written, or not announced, by detector and step",
    ["detector", "step"],
    registry=registry,
)
WINDOW_CAPS_TOTAL = Counter(
    "rudix_ai_security_window_caps_total",
    "Subjects with more history than a detector reads, by detector",
    ["detector"],
    registry=registry,
)
ISSUES_TOTAL = Counter(
    "rudix_ai_security_issues_total",
    "Issues opened or updated, by detector and severity",
    ["detector", "severity", "change"],
    registry=registry,
)
RETENTION_ERRORS_TOTAL = Counter(
    "rudix_ai_security_retention_errors_total",
    "Retention and partition steps that failed and were skipped, by step",
    ["step"],
    registry=registry,
)
RETENTION_ROWS_TOTAL = Counter(
    "rudix_ai_security_retention_rows_total",
    "Rows removed by AI Protect retention, by record type",
    ["record"],
    registry=registry,
)
STATS_CORRECTED_TOTAL = Counter(
    "rudix_ai_security_stats_corrected_total",
    "Daily count rows that the nightly recount had to change",
    registry=registry,
)
STATS_RECOUNT_ORGANIZATIONS_TOTAL = Counter(
    "rudix_ai_security_stats_recount_organizations_total",
    "Organizations of the nightly recount, by outcome",
    ["outcome"],
    registry=registry,
)

DETECTOR_TIMEOUTS_TOTAL = Counter(
    "rudix_ai_security_detector_timeouts_total",
    "Organization patterns stopped by their time budget",
    registry=registry,
)
DETECTOR_FAILURES_TOTAL = Counter(
    "rudix_ai_security_content_detector_failures_total",
    "Content detectors that could not run on a text, for example with an invalid configuration",
    registry=registry,
)
TOPIC_CONFIRMATIONS_TOTAL = Counter(
    "rudix_ai_security_topic_confirmations_total",
    "Medium topic matches sent to, or kept from, the utility model, by outcome",
    ["outcome"],
    registry=registry,
)
TOPIC_COST_USD_TOTAL = Counter(
    "rudix_ai_security_topic_cost_usd_total",
    "Estimated cost in USD of finding topics, by stage",
    ["stage"],
    registry=registry,
)
TOPIC_ERRORS_TOTAL = Counter(
    "rudix_ai_security_topic_errors_total",
    "Topic checks that did not finish, by reason",
    ["reason"],
    registry=registry,
)
TOPIC_EVENTS_TOTAL = Counter(
    "rudix_ai_security_topic_events_total",
    "Stored events that got a restricted topic, or whose check was given up, by outcome",
    ["outcome"],
    registry=registry,
)
UNTAGGED_EVENTS = Gauge(
    "rudix_ai_security_untagged_events",
    "Evaluated events that still wait for their restricted topics",
    registry=registry,
    multiprocess_mode="mostrecent",
)
ANSWER_TOPIC_CHECKS_TOTAL = Counter(
    "rudix_ai_security_answer_topic_checks_total",
    "Restricted topic checks of chat and agent answers, by stage and outcome",
    ["stage", "outcome"],
    registry=registry,
)

OUTBOUND_CHECKS_TOTAL = Counter(
    "rudix_ai_security_outbound_checks_total",
    "Checks of content before it leaves Rudix, by exit point and outcome",
    ["point", "outcome"],
    registry=registry,
)
OUTBOUND_CHECK_SECONDS = Histogram(
    "rudix_ai_security_outbound_check_seconds",
    "Duration of the checks of content before it leaves Rudix, by exit point",
    ["point"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0),
    registry=registry,
)

DATA_SCAN_DOCUMENTS_TOTAL = Counter(
    "rudix_ai_security_data_scan_documents_total",
    "Documents checked against data scan policies, by source and outcome",
    ["source", "outcome"],
    registry=registry,
)
RESCAN_DOCUMENT_ERRORS_TOTAL = Counter(
    "rudix_ai_security_rescan_document_errors_total",
    "Documents a rescan passed over because their scan failed",
    registry=registry,
)
RESCAN_RUNS_TOTAL = Counter(
    "rudix_ai_security_rescan_runs_total",
    "Finished rescans, by outcome",
    ["outcome"],
    registry=registry,
)


def count(counter: Counter, amount: float = 1, **labels: str) -> None:
    if amount > 0 and is_metrics_enabled():
        (counter.labels(**labels) if labels else counter).inc(amount)


def observe(histogram: Histogram, seconds: float, **labels: str) -> None:
    if is_metrics_enabled():
        histogram.labels(**labels).observe(seconds)


def set_lag(seconds: float) -> None:
    if is_metrics_enabled():
        DETECTION_LAG_SECONDS.set(max(seconds, 0.0))


def set_untagged(events: int) -> None:
    if is_metrics_enabled():
        UNTAGGED_EVENTS.set(events)


# ``app.models.ai_security.DetectorKey``; the core does not import models.
DETECTORS = (
    "cross_scope_exposure",
    "mass_destructive_writes",
    "data_harvesting",
    "broad_sharing",
    "restricted_topic",
    "sensitive_output",
)

# A series that starts at 0 lets ``increase()`` see the first failure of a process.
for _source in ("chat", "agent_tool", "bot", "share", "webhook", "mcp", "guard"):
    ACTIVITY_EMIT_FAILURES_TOTAL.labels(source=_source)
for _outcome in ("stored", "duplicate", "rejected"):
    ACTIVITY_INGEST_TOTAL.labels(outcome=_outcome)
for _outcome in (
    "confirmed",
    "rejected",
    "invalid",
    "failed",
    "over_run_limit",
    "over_daily_limit",
    "over_user_limit",
    "no_counter",
    "timeout",
):
    TOPIC_CONFIRMATIONS_TOTAL.labels(outcome=_outcome)
for _outcome in ("tagged", "given_up"):
    TOPIC_EVENTS_TOTAL.labels(outcome=_outcome)
for _stage in ("embedding", "confirmation"):
    TOPIC_COST_USD_TOTAL.labels(stage=_stage)
for _reason in ("failed", "timeout"):
    TOPIC_ERRORS_TOTAL.labels(reason=_reason)
for _source in ("ingestion", "rescan"):
    for _outcome in ("allow", "warn", "restricted", "quarantine", "reject"):
        DATA_SCAN_DOCUMENTS_TOTAL.labels(source=_source, outcome=_outcome)
for _outcome in ("completed", "failed"):
    RESCAN_RUNS_TOTAL.labels(outcome=_outcome)
for _stage in ("question", "context", "answer"):
    for _outcome in ("passed", "blocked", "unconfirmed", "failed", "timeout"):
        ANSWER_TOPIC_CHECKS_TOTAL.labels(stage=_stage, outcome=_outcome)
for _point in ("bot", "share", "webhook", "tool", "external_tool", "answer"):
    for _outcome in (
        "allowed",
        "redacted",
        "needs_approval",
        "blocked",
        "unchecked_allowed",
        "unchecked_blocked",
    ):
        OUTBOUND_CHECKS_TOTAL.labels(point=_point, outcome=_outcome)
for _outcome in ("counted", "busy", "failed"):
    STATS_RECOUNT_ORGANIZATIONS_TOTAL.labels(outcome=_outcome)
for _step in ("ensure_partition", "drop_partition"):
    RETENTION_ERRORS_TOTAL.labels(step=_step)
for _detector in DETECTORS:
    DETECTOR_ERRORS_TOTAL.labels(detector=_detector)
    WINDOW_CAPS_TOTAL.labels(detector=_detector)
    for _step in ("write", "announce"):
        ISSUE_ERRORS_TOTAL.labels(detector=_detector, step=_step)
