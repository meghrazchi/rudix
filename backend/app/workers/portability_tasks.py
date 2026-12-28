"""Organization archive beat tasks (1.7.0, R17-03).

``portability.archives.purge_expired`` runs every ``PORTABILITY_RETENTION_INTERVAL_SECONDS``
on the default queue. Export and import job tasks (later packages) run on the
``portability`` queue (``settings.celery_queue_portability``), consumed by the ingest pool.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from celery.exceptions import MaxRetriesExceededError

from app.clients.object_storage_client import get_object_storage_client
from app.core.logging import get_logger
from app.db.session import maintenance_session
from app.domains.portability.services.retention import purge_expired
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

_logger = get_logger("events.portability")


async def _purge_async() -> dict[str, Any]:
    client = get_object_storage_client()
    if client is None:
        _logger.warning("portability.retention.storage_unavailable")
        return {"expired": 0, "objects_deleted": 0, "failed": 0, "skipped": 1}
    async with maintenance_session() as session:
        result: dict[str, Any] = dict(await purge_expired(session, client))
        await session.commit()
    return result


@celery_app.task(
    name="portability.archives.purge_expired", bind=True, base=RudixTask, ignore_result=True
)
def purge_expired_archives(self: RudixTask) -> dict[str, Any]:
    """Delete expired archives and uploaded import files."""
    return run_async(_purge_async())


# ---- R17-04: full organization export --------------------------------------------------

BUSY_RETRY_SECONDS = 60
BUSY_MAX_RETRIES = 30


async def _export_async(organization_id: str, job_id: str, passphrase_envelope: str) -> str:
    from app.application.portability.export_job import run_export_job
    from app.domains.portability.services.export.passphrase import (
        PassphraseEnvelopeError,
        open_passphrase,
    )

    try:
        passphrase = open_passphrase(passphrase_envelope)
    except PassphraseEnvelopeError:
        from app.application.portability.export_job import fail_unopened_job

        await fail_unopened_job(UUID(organization_id), UUID(job_id))
        return "failed"
    return await run_export_job(
        organization_id=UUID(organization_id), job_id=UUID(job_id), passphrase=passphrase
    )


async def _fail_busy(organization_id: str, job_id: str) -> None:
    from app.application.portability.export_job import MESSAGE_BUSY, fail_job

    await fail_job(UUID(organization_id), UUID(job_id), MESSAGE_BUSY, "busy")


@celery_app.task(
    name="portability.export.run",
    bind=True,
    base=RudixTask,
    ignore_result=True,
    autoretry_for=(),
)
def run_export(
    self: RudixTask, *, organization_id: str, job_id: str, passphrase_envelope: str
) -> str:
    """Build one organization archive. The sealed passphrase is the only secret argument."""
    outcome = run_async(_export_async(organization_id, job_id, passphrase_envelope))
    if outcome == "busy":
        # The instance-wide job cap is reached: try again shortly (the envelope expires).
        try:
            raise self.retry(countdown=BUSY_RETRY_SECONDS, max_retries=BUSY_MAX_RETRIES)
        except MaxRetriesExceededError:
            # Never leave the job queued forever: say so, so the owner can start it again.
            run_async(_fail_busy(organization_id, job_id))
            return "failed"
    return outcome


def enqueue_export(*, organization_id: UUID, job_id: UUID, passphrase: str) -> None:
    """Send the export task with a sealed passphrase (called after the job row is committed)."""
    from app.domains.portability.services.export.passphrase import seal_passphrase

    run_export.apply_async(
        kwargs={
            "organization_id": str(organization_id),
            "job_id": str(job_id),
            "passphrase_envelope": seal_passphrase(passphrase),
        }
    )
