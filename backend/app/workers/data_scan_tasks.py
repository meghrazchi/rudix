"""Celery tasks of data scan policies (1.9.0, R19-06), on the default queue.

- ``ai_security.rescan.run``: one batch of an organization's rescan; queues the next one after
  ``AI_SECURITY_RESCAN_PAUSE_SECONDS``;
- ``ai_security.document.rescan``: one document, after its finding was reviewed;
- ``ai_security.rescan.resume`` (beat): queues rescans whose next batch is overdue;
- ``ai_security.over_shared.refresh`` (beat): recomputes the over-shared flag of findings.

All are idempotent and safe under redelivery and a worker kill (``application/ai_security``).
"""

from __future__ import annotations

from uuid import UUID

from app.application.ai_security.rescan import (
    DOCUMENT_TASK,
    RUN_TASK,
    refresh_over_shared,
    rescan_document,
    resume_overdue,
    run_batch,
)
from app.core.config import settings
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app


def _send(organization_id: UUID, run_id: UUID, countdown: int = 0) -> None:
    run_rescan.apply_async(
        kwargs={"organization_id": str(organization_id), "run_id": str(run_id)},
        countdown=countdown,
    )


@celery_app.task(name=RUN_TASK, bind=True, base=RudixTask, ignore_result=True)
def run_rescan(self: RudixTask, *, organization_id: str, run_id: str) -> bool:
    organization, run = UUID(organization_id), UUID(run_id)
    more = run_async(run_batch(organization, run))
    if more:
        _send(organization, run, settings.ai_security_rescan_pause_seconds)
    return more


@celery_app.task(name=DOCUMENT_TASK, bind=True, base=RudixTask, ignore_result=True)
def rescan_one(self: RudixTask, *, organization_id: str, document_id: str) -> bool:
    return bool(run_async(rescan_document(UUID(organization_id), UUID(document_id))))


@celery_app.task(name="ai_security.rescan.resume", bind=True, base=RudixTask, ignore_result=True)
def resume_rescans(self: RudixTask) -> int:
    return run_async(resume_overdue(_send))


@celery_app.task(
    name="ai_security.over_shared.refresh", bind=True, base=RudixTask, ignore_result=True
)
def refresh_over_shared_flags(self: RudixTask) -> dict[str, int]:
    return run_async(refresh_over_shared())
