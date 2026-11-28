"""Prometheus metrics for payments and billing webhooks (0.9.0, B1, R09-03).

Registered on the shared registry of ``app.core.metrics`` and exported by ``GET /metrics``.
Labels are fixed sets: the provider name, the normalised event type, and an outcome; never
an organisation, customer, event id, or amount.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Literal

from prometheus_client import Counter, Histogram

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger("observability.metrics")

WebhookResult = Literal[
    "processed",
    "ignored",
    "duplicate",
    "rejected",
    "failed",
    "invalid_signature",
    "stale_timestamp",
    "invalid_payload",
]
ReconcileResult = Literal["success", "partial", "failed", "skipped"]

BILLING_WEBHOOK_EVENTS_TOTAL = Counter(
    "rudix_billing_webhook_events_total",
    "Payment provider webhook deliveries by normalised event type and result",
    ["provider", "event_type", "result"],
    registry=registry,
)
BILLING_WEBHOOK_LAG_SECONDS = Histogram(
    "rudix_billing_webhook_lag_seconds",
    "Seconds between a provider event's creation and its receipt",
    ["provider"],
    buckets=(1, 5, 15, 60, 300, 900, 3600, 21600, 86400),
    registry=registry,
)
BILLING_PAYMENT_FAILURES_TOTAL = Counter(
    "rudix_billing_payment_failures_total",
    "Failed subscription payments reported by the payment provider",
    ["provider"],
    registry=registry,
)
# 1.0.0 (B1): rows removed by ``billing.purge_webhook_events`` (retention).
BILLING_WEBHOOK_EVENTS_PURGED_TOTAL = Counter(
    "rudix_billing_webhook_events_purged_total",
    "Billing webhook event rows deleted by the retention purge",
    registry=registry,
)
BILLING_RECONCILE_RUNS_TOTAL = Counter(
    "rudix_billing_reconcile_runs_total",
    "Subscription reconciliation runs by result",
    ["result"],
    registry=registry,
)


def record_webhook_event(provider: str, event_type: str, result: WebhookResult) -> None:
    if not is_metrics_enabled():
        return
    try:
        BILLING_WEBHOOK_EVENTS_TOTAL.labels(
            provider=provider, event_type=event_type, result=result
        ).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_webhook_event_failed: %s", exc)


def observe_webhook_lag(provider: str, lag_seconds: float) -> None:
    if not is_metrics_enabled():
        return
    try:
        BILLING_WEBHOOK_LAG_SECONDS.labels(provider=provider).observe(max(0.0, lag_seconds))
    except Exception as exc:  # pragma: no cover
        logger.debug("metrics.observe_webhook_lag_failed: %s", exc)


def record_payment_failure(provider: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        BILLING_PAYMENT_FAILURES_TOTAL.labels(provider=provider).inc()
    except Exception as exc:  # pragma: no cover
        logger.debug("metrics.record_payment_failure_failed: %s", exc)


def record_reconcile_run(result: ReconcileResult) -> None:
    if not is_metrics_enabled():
        return
    try:
        BILLING_RECONCILE_RUNS_TOTAL.labels(result=result).inc()
    except Exception as exc:  # pragma: no cover
        logger.debug("metrics.record_reconcile_run_failed: %s", exc)


# ---------------------------------------------------------------------------
# Plan stage limits and per-stage chat cost (0.9.0, B2, R09-09)
# ---------------------------------------------------------------------------

# A plan label is a catalogue-shaped key (lower-case slug of at most 32 characters, which
# includes ``manual``) or ``other``, so a stored value can never blow up the label set.
_PLAN_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
OTHER_PLAN_LABEL = "other"

CHAT_STAGE_BLOCKED_TOTAL = Counter(
    "rudix_chat_stage_blocked_total",
    "Optional chat stages that flags, profile, or policy enabled but the plan excluded",
    ["stage"],
    registry=registry,
)
CHAT_STAGE_COST_USD_TOTAL = Counter(
    "rudix_chat_stage_cost_usd_total",
    "Provider cost of completed chat runs by ledger stage and plan, in USD",
    ["stage", "plan"],
    registry=registry,
)
CHAT_COST_QUESTIONS_TOTAL = Counter(
    "rudix_chat_cost_questions_total",
    "Completed chat runs counted for cost per question, by plan",
    ["plan"],
    registry=registry,
)


def plan_label(plan_key: str | None) -> str:
    if plan_key is not None and _PLAN_LABEL_RE.match(plan_key):
        return plan_key
    return OTHER_PLAN_LABEL


def record_chat_stage_blocked(stage: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        CHAT_STAGE_BLOCKED_TOTAL.labels(stage=stage).inc()
    except Exception as exc:  # pragma: no cover
        logger.debug("metrics.record_chat_stage_blocked_failed: %s", exc)


def record_chat_stage_costs(costs: Mapping[str, float | None], plan_key: str | None) -> None:
    """One completed run: each stage's cost (stages without a cost are skipped) and one
    question for the plan."""
    if not is_metrics_enabled():
        return
    plan = plan_label(plan_key)
    try:
        for stage, cost in costs.items():
            if cost is not None and cost > 0:
                CHAT_STAGE_COST_USD_TOTAL.labels(stage=stage, plan=plan).inc(cost)
        CHAT_COST_QUESTIONS_TOTAL.labels(plan=plan).inc()
    except Exception as exc:  # pragma: no cover
        logger.debug("metrics.record_chat_stage_costs_failed: %s", exc)


def record_webhook_events_purged(count: int) -> None:
    if not is_metrics_enabled() or count <= 0:
        return
    try:
        BILLING_WEBHOOK_EVENTS_PURGED_TOTAL.inc(count)
    except Exception as exc:  # pragma: no cover - metrics must never break a task
        logger.debug("metrics.record_webhook_events_purged_failed: %s", exc)
