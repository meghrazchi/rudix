"""Organization import tasks (1.7.0, R17-06): validation on the ``portability`` queue."""

from __future__ import annotations

from uuid import UUID

from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

BUSY_RETRY_SECONDS = 60
BUSY_MAX_RETRIES = 30


async def _validate_async(organization_id: str, job_id: str, passphrase_envelope: str) -> str:
    from app.application.portability.import_validate import (
        fail_unopened_validation,
        run_validation_job,
    )
    from app.domains.portability.services.export.passphrase import (
        PassphraseEnvelopeError,
        open_passphrase,
    )

    try:
        passphrase = open_passphrase(passphrase_envelope)
    except PassphraseEnvelopeError:
        await fail_unopened_validation(UUID(organization_id), UUID(job_id))
        return "validation_failed"
    return await run_validation_job(
        organization_id=UUID(organization_id), job_id=UUID(job_id), passphrase=passphrase
    )


@celery_app.task(
    name="portability.import.validate",
    bind=True,
    base=RudixTask,
    ignore_result=True,
    autoretry_for=(),
)
def run_import_validation(
    self: RudixTask, *, organization_id: str, job_id: str, passphrase_envelope: str
) -> str:
    """Verify and validate one uploaded archive; the sealed passphrase is the only secret."""
    outcome = run_async(_validate_async(organization_id, job_id, passphrase_envelope))
    if outcome == "busy":
        raise self.retry(countdown=BUSY_RETRY_SECONDS, max_retries=BUSY_MAX_RETRIES)
    return outcome


def enqueue_import_validation(*, organization_id: UUID, job_id: UUID, passphrase: str) -> None:
    """Send the validation task with a sealed passphrase (after the job row is committed)."""
    from app.domains.portability.services.export.passphrase import seal_passphrase

    run_import_validation.apply_async(
        kwargs={
            "organization_id": str(organization_id),
            "job_id": str(job_id),
            "passphrase_envelope": seal_passphrase(passphrase),
        }
    )


# ---- R17-07: apply -------------------------------------------------------------------------


async def _apply_async(organization_id: str, job_id: str, passphrase_envelope: str) -> str:
    from app.application.portability.import_apply import fail_unopened_apply, run_apply_job
    from app.domains.portability.services.export.passphrase import (
        PassphraseEnvelopeError,
        open_passphrase,
    )

    try:
        passphrase = open_passphrase(passphrase_envelope)
    except PassphraseEnvelopeError:
        await fail_unopened_apply(UUID(organization_id), UUID(job_id))
        return "failed"
    return await run_apply_job(
        organization_id=UUID(organization_id), job_id=UUID(job_id), passphrase=passphrase
    )


@celery_app.task(
    name="portability.import.apply",
    bind=True,
    base=RudixTask,
    ignore_result=True,
    autoretry_for=(),
)
def run_import_apply(
    self: RudixTask, *, organization_id: str, job_id: str, passphrase_envelope: str
) -> str:
    """Apply one validated archive into a new organization (resumes from its checkpoint)."""
    outcome = run_async(_apply_async(organization_id, job_id, passphrase_envelope))
    if outcome == "busy":
        raise self.retry(countdown=BUSY_RETRY_SECONDS, max_retries=BUSY_MAX_RETRIES)
    return outcome


def enqueue_import_apply(*, organization_id: UUID, job_id: UUID, passphrase: str) -> None:
    """Send the apply task with a sealed passphrase (after the job row is committed)."""
    from app.domains.portability.services.export.passphrase import seal_passphrase

    run_import_apply.apply_async(
        kwargs={
            "organization_id": str(organization_id),
            "job_id": str(job_id),
            "passphrase_envelope": seal_passphrase(passphrase),
        }
    )
