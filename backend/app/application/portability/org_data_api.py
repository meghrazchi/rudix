"""Workflows behind the full export and import API (R17-09).

Route handlers stay thin: they call these functions, which raise ``PortabilityApiError`` (a
safe ``code`` and message, never content or the passphrase) that the HTTP adapter maps to the
repo's ``{"code", "message"}`` error payload. Every function runs in the request transaction
and commits where it must hand a job to a worker.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import org_data_audit as audit
from app.application.portability.export_job import create_export_job
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.admin.schemas.portability import WorkspaceExportRequest
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.portability.services import job_guard
from app.domains.portability.services.export.options import ExportOptions
from app.models.portability import WorkspacePortabilityJob

_logger = get_logger("portability.api")

FLAG_FULL_EXPORT: Final[str] = "organization_full_export"
CANCELLABLE: Final[tuple[str, ...]] = ("queued", "running")
MESSAGE_QUEUE: Final[str] = "The job could not be queued. Try again in a moment."


class PortabilityApiError(Exception):
    """A refusal with an HTTP status, a stable code and a safe message."""

    def __init__(
        self, status_code: int, code: str, message: str, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


def not_found() -> PortabilityApiError:
    return PortabilityApiError(404, "not_found", "Portability job not found")


def conflict(code: str, message: str, **extra: Any) -> PortabilityApiError:
    return PortabilityApiError(409, code, message, extra or None)


async def require_full_export_flag(session: AsyncSession, organization_id: UUID) -> None:
    enabled = await FeatureFlagService().is_enabled(
        session, organization_id=organization_id, flag_name=FLAG_FULL_EXPORT
    )
    if not enabled:
        raise PortabilityApiError(
            403, "feature_disabled", "Full organization export is not enabled for this workspace."
        )


def check_passphrase(passphrase: str | None) -> str:
    """The passphrase for a new archive, or a 422 naming only the rule that failed."""
    if passphrase is None or len(passphrase) < settings.portability_min_passphrase_length:
        raise PortabilityApiError(
            422,
            "passphrase_invalid",
            "The passphrase must have at least "
            f"{settings.portability_min_passphrase_length} characters.",
        )
    return passphrase


def export_options(request: WorkspaceExportRequest) -> ExportOptions:
    chosen = request.options
    if chosen is None:
        return ExportOptions()
    if chosen.date_from and chosen.date_to and chosen.date_from > chosen.date_to:
        raise PortabilityApiError(422, "date_range_invalid", "date_from must not be after date_to")
    return ExportOptions(
        strict=chosen.strict,
        freeze=chosen.freeze,
        include_objects=chosen.include_objects,
        include_vectors=chosen.include_vectors,
        include_graph=chosen.include_graph,
        exclude_evaluation_results=chosen.exclude_evaluation_results,
        date_from=chosen.date_from,
        date_to=chosen.date_to,
        date_scopes=frozenset(chosen.date_scopes),
    )


async def start_full_export(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    request: WorkspaceExportRequest,
    request_id: str | None,
) -> tuple[WorkspacePortabilityJob, str]:
    """Create the job and its audit row, commit, and return the job with the passphrase.

    The caller sends the task (``enqueue``) with the returned passphrase after this commit.
    """
    passphrase = check_passphrase(
        request.passphrase.get_secret_value() if request.passphrase else None
    )
    options = export_options(request)
    try:
        job = await create_export_job(
            session, organization_id=organization_id, user_id=actor_user_id, options=options
        )
    except job_guard.JobAlreadyRunning as exc:
        raise conflict(
            "job_already_running",
            "A portability job is already running for this workspace.",
            job_id=str(exc.job_id),
        ) from exc
    await audit.record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=audit.EXPORT_REQUESTED,
        job=job,
        request_id=request_id,
        extra={
            "strict": options.strict,
            "freeze": options.freeze,
            "partial": options.partial,
            "include_objects": options.include_objects,
            "include_vectors": options.include_vectors,
            "include_graph": options.include_graph,
        },
    )
    await session.commit()
    await session.refresh(job)
    return job, passphrase


async def load_job(
    session: AsyncSession, organization_id: UUID, job_id: UUID, *, job_type: str | None = None
) -> WorkspacePortabilityJob:
    """A full-archive job of the organization; anything else (also another's) is a 404."""
    stmt = select(WorkspacePortabilityJob).where(
        WorkspacePortabilityJob.id == job_id,
        WorkspacePortabilityJob.organization_id == organization_id,
        WorkspacePortabilityJob.kind == job_guard.FULL_KIND,
    )
    if job_type is not None:
        stmt = stmt.where(WorkspacePortabilityJob.job_type == job_type)
    job = (await session.execute(stmt)).scalar_one_or_none()
    if job is None:
        raise not_found()
    return job


async def fail_enqueue(
    session: AsyncSession,
    job: WorkspacePortabilityJob,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    request_id: str | None,
    error_type: str,
    terminal: bool = True,
) -> PortabilityApiError:
    """The broker or the passphrase seal failed after the commit: say so, audit it.

    ``terminal`` ends the job (an export that will never run); a validation or apply request
    leaves the job as it was so the owner can ask again.
    """
    _logger.error("portability.api.enqueue_failed", job_id=str(job.id), error_type=error_type)
    if terminal:
        job.status = "failed"
        job.stage = "failed"
        job.error_message = MESSAGE_QUEUE
        job.completed_at = datetime.now(UTC)
    await audit.record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=audit.JOB_FAILED,
        job=job,
        request_id=request_id,
        extra={"reason": "enqueue_failed"},
    )
    await session.commit()
    return PortabilityApiError(503, "queue_unavailable", MESSAGE_QUEUE)


def downloadable_key(job: WorkspacePortabilityJob) -> str:
    """The object key of a finished, unexpired export archive, else a 404 or 409."""
    if job.status != "completed" or job.archive_object_key is None:
        raise conflict("archive_not_available", "The archive is not available.")
    if job.expires_at is not None:
        expires = job.expires_at if job.expires_at.tzinfo else job.expires_at.replace(tzinfo=UTC)
        if expires <= datetime.now(UTC):
            raise PortabilityApiError(410, "archive_expired", "The archive has expired.")
    return job.archive_object_key


async def request_cancel(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    job_id: UUID,
    request_id: str | None,
) -> WorkspacePortabilityJob:
    job = await load_job(session, organization_id, job_id)
    if job.status not in CANCELLABLE:
        raise conflict("job_not_cancellable", "Only a queued or running job can be cancelled.")
    if job.cancel_requested_at is None:
        job.cancel_requested_at = datetime.now(UTC)
        await audit.record(
            session,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=audit.JOB_CANCEL_REQUESTED,
            job=job,
            request_id=request_id,
        )
    await session.commit()
    await session.refresh(job)
    return job
