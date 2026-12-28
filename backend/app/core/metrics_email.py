"""Prometheus metrics for transactional email.

Labels are two fixed sets, the event type and a status: never an address, a user, an
organization, or provider text.
"""

from __future__ import annotations

import logging
from typing import Literal

from prometheus_client import Counter

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger("observability.metrics")

# queued: handed to the queue; queue_failed: the broker refused it; sent / failed: the
# provider's answer to one attempt; opted_out, disabled: not sent by a setting; duplicate: a
# repeated task found the message already sent; skipped: nothing to send any more.
EmailMessageStatus = Literal[
    "queued",
    "queue_failed",
    "sent",
    "failed",
    "opted_out",
    "disabled",
    "duplicate",
    "skipped",
]

EMAIL_MESSAGES_TOTAL = Counter(
    "rudix_email_messages_total",
    "Transactional email by event type and status",
    ["event_type", "status"],
    registry=registry,
)


def record_email_message(event_type: str, status: EmailMessageStatus) -> None:
    if not is_metrics_enabled():
        return
    try:
        EMAIL_MESSAGES_TOTAL.labels(event_type=event_type, status=status).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_email_message_failed: %s", exc)
