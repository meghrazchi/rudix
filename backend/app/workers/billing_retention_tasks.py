"""Billing webhook event retention (1.0.0, B1), default queue.

``billing.purge_webhook_events`` (daily, 03:40 UTC) deletes ``billing_webhook_events`` rows
received more than ``BILLING_WEBHOOK_EVENT_RETENTION_DAYS`` ago, oldest first, in batches of
``PURGE_BATCH_SIZE`` with one commit per batch and at most ``PURGE_MAX_BATCHES`` per run (the
next run continues). The rows are the dedupe record of deliveries; a provider replays an
event only within its retry window (days), far inside the retention minimum (7 days). A
replay older than the stored subscription state is still ignored after its row is gone: the
``last_event_created_at`` rule does not need the event row.

Idempotent: a retry deletes what is still older than the cutoff, and nothing else. Runs with
``maintenance_session()`` (the table is an RLS lookup table, written before a tenant binds).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_billing import record_webhook_events_purged
from app.db.session import maintenance_session
from app.domains.billing.repositories.billing import BillingRepository
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

PURGE_TASK = "billing.purge_webhook_events"
PURGE_BATCH_SIZE = 1000
PURGE_MAX_BATCHES = 100

_logger = get_logger("events.billing.retention")
_repo = BillingRepository()


async def purge_webhook_events(now: datetime) -> dict[str, Any]:
    """Delete webhook event rows older than the retention window; return the counts."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    cutoff = now - timedelta(days=settings.billing_webhook_event_retention_days)
    purged = 0
    batches = 0
    while batches < PURGE_MAX_BATCHES:
        async with maintenance_session() as session:
            deleted = await _repo.purge_events_before(
                session, cutoff=cutoff, limit=PURGE_BATCH_SIZE
            )
            await session.commit()
        batches += 1
        purged += deleted
        record_webhook_events_purged(deleted)
        if deleted < PURGE_BATCH_SIZE:
            break
    _logger.info(
        "billing.webhook_events.purged",
        purged=purged,
        batches=batches,
        retention_days=settings.billing_webhook_event_retention_days,
    )
    return {"purged": purged, "batches": batches, "cutoff": cutoff.isoformat()}


@celery_app.task(name=PURGE_TASK, bind=True, base=RudixTask, ignore_result=True)
def purge_webhook_events_task(self: RudixTask) -> dict[str, Any]:
    """Apply the billing webhook event retention window."""
    return run_async(purge_webhook_events(datetime.now(UTC)))
