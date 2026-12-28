"""Celery task that posts one webhook delivery (1.9.0, R19-04); idempotent per attempt."""

from __future__ import annotations

from uuid import UUID

from app.domains.webhooks.services.event_delivery import DELIVER_TASK, deliver_event
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app


@celery_app.task(name=DELIVER_TASK, bind=True, base=RudixTask, ignore_result=True)
def deliver_webhook_event(
    self: RudixTask, *, organization_id: str, delivery_id: str, attempt: int
) -> str:
    return run_async(deliver_event(UUID(organization_id), UUID(delivery_id), attempt))
