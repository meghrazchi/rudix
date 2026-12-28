"""Prometheus metrics of the evaluation run engine v2 (1.8.0, R18-08).

Uses the shared ``registry`` of ``app.core.metrics``. Labels are fixed names (outcome, item
status, error code from a closed set), never organization, user, run or question data.
"""

from __future__ import annotations

from datetime import UTC, datetime

from prometheus_client import Counter, Histogram

from app.core.metrics import is_metrics_enabled, registry

RUN_OUTCOMES = ("passed", "completed_with_errors", "failed", "cancelled", "budget_exceeded")
ITEM_STATUSES = ("scored", "errored", "skipped")
RECOVERY_ACTIONS = ("requeued", "failed")
# ``judge_`` plus the executor error codes, and the two verdicts the judge sets itself.
JUDGE_ERROR_CODES = (
    "judge_invalid_output",
    "provider_not_allowed",
    "judge_provider_busy",
    "judge_provider_unavailable",
    "judge_provider_error",
    "judge_provider_rate_limited",
    "judge_provider_timeout",
    "judge_provider_internal_error",
    "judge_dependency_unavailable",
    "judge_provider_blocked",
    "judge_context_too_long",
    "judge_invalid_provider_response",
    "judge_provider_not_configured",
    "judge_invalid_configuration",
    "judge_item_failed",
)
_OTHER = "other"

RUNS_TOTAL = Counter(
    "rudix_evaluation_runs_total",
    "Evaluation runs that reached a final state, by outcome",
    ["outcome"],
    registry=registry,
)
ITEMS_TOTAL = Counter(
    "rudix_evaluation_items_total",
    "Evaluation run items finished, by status",
    ["status"],
    registry=registry,
)
ITEM_SECONDS = Histogram(
    "rudix_evaluation_item_duration_seconds",
    "Duration of one evaluation run item, retries and judge included",
    buckets=(0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600),
    registry=registry,
)
QUEUE_WAIT_SECONDS = Histogram(
    "rudix_evaluation_queue_wait_seconds",
    "Time from creating an evaluation run to the start of its work",
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200),
    registry=registry,
)
JUDGE_ERRORS_TOTAL = Counter(
    "rudix_evaluation_judge_errors_total",
    "Items whose judge verdict failed, by error code",
    ["code"],
    registry=registry,
)
TOKENS_TOTAL = Counter(
    "rudix_evaluation_tokens_total",
    "Tokens booked on evaluation results, by direction",
    ["direction"],
    registry=registry,
)
COST_USD_TOTAL = Counter(
    "rudix_evaluation_cost_usd_total",
    "Estimated cost in USD booked on evaluation results",
    registry=registry,
)
RECOVERIES_TOTAL = Counter(
    "rudix_evaluation_run_recoveries_total",
    "Stuck evaluation runs the recovery task re-enqueued or failed",
    ["action"],
    registry=registry,
)


SCHEDULE_TICKS_TOTAL = Counter(
    "rudix_evaluation_schedule_ticks_total",
    "Due evaluation schedule ticks, by result",
    ["result"],
    registry=registry,
)
SCHEDULE_RESULTS = (
    "started",
    "previous_run_active",
    "quota_exceeded",
    "unavailable",
    "disabled",
    "feature_disabled",
)


def record_schedule_tick(result: str) -> None:
    if is_metrics_enabled():
        label = result if result in SCHEDULE_RESULTS else _OTHER
        SCHEDULE_TICKS_TOTAL.labels(result=label).inc()


def record_run_final(outcome: str) -> None:
    if is_metrics_enabled():
        RUNS_TOTAL.labels(outcome=outcome if outcome in RUN_OUTCOMES else _OTHER).inc()


def record_item(
    status: str,
    *,
    seconds: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    judge_error: str | None = None,
) -> None:
    if not is_metrics_enabled():
        return
    ITEMS_TOTAL.labels(status=status if status in ITEM_STATUSES else _OTHER).inc()
    ITEM_SECONDS.observe(max(0.0, seconds))
    TOKENS_TOTAL.labels(direction="input").inc(max(0, input_tokens))
    TOKENS_TOTAL.labels(direction="output").inc(max(0, output_tokens))
    COST_USD_TOTAL.inc(max(0.0, cost_usd))
    if judge_error:
        code = judge_error if judge_error in JUDGE_ERROR_CODES else _OTHER
        JUDGE_ERRORS_TOTAL.labels(code=code).inc()


def record_queue_wait(created_at: datetime) -> None:
    """Seconds since the run was created (a naive timestamp is read as UTC)."""
    if not is_metrics_enabled():
        return
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    QUEUE_WAIT_SECONDS.observe(max(0.0, (datetime.now(UTC) - created_at).total_seconds()))


def record_recovery(action: str) -> None:
    if is_metrics_enabled():
        RECOVERIES_TOTAL.labels(action=action if action in RECOVERY_ACTIONS else _OTHER).inc()


def prime_evaluation_metrics() -> None:
    """Create the alerted series at 0 so ``increase()`` sees the first event."""
    for status in ITEM_STATUSES:
        ITEMS_TOTAL.labels(status=status)
    for action in RECOVERY_ACTIONS:
        RECOVERIES_TOTAL.labels(action=action)
    for outcome in RUN_OUTCOMES:
        RUNS_TOTAL.labels(outcome=outcome)


prime_evaluation_metrics()
