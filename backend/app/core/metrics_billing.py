"""Prometheus metrics for payments and billing webhooks (0.9.0, B1, R09-03).

Registered on the shared registry of ``app.core.metrics`` and exported by ``GET /metrics``.
Labels are fixed sets: the provider name, the normalised event type, and an outcome; never
an organisation, customer, event id, or amount.
"""

from __future__ import annotations

import logging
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
