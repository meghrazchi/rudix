"""Workflows behind the owner import API (R17-09).

The imported organization is always new (D10). The caller of the API stays a member of the
organization it acts for; membership and the owner of the new organization come from the
archive's members (matched by email, ``mapping`` can rename or drop them). Uploads, validation
and apply reuse the R17-06 to R17-08 services; the report returned to an API caller is always
``report_view(report, "owner")``.
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.portability import org_data_audit as audit
from app.application.portability.import_validate import STARTABLE_STATUSES
from app.application.portability.org_data_api import (
    PortabilityApiError,
    conflict,
    load_job,
)
from app.core.config import settings
from app.domains.portability.schemas.api import ImportUploadStatusResponse
from app.domains.portability.services import job_guard
from app.domains.portability.services.apply.options import (
    ApplyOptions,
    MappingError,
    attach_options,
    parse_mapping,
)
from app.domains.portability.services.apply.progress import ApplyState
from app.domains.portability.services.import_ import upload
from app.domains.portability.services.import_.report_view import report_view
from app.domains.portability.services.import_.schemas import ImportValidationReport
from app.models.portability import WorkspacePortabilityJob

OWNER_AUDIENCE: Final = "owner"
_STATUS_BY_ERROR: Final[dict[type[upload.UploadError], int]] = {
    upload.UploadNotFound: 404,
    upload.UploadClosed: 409,
    upload.UploadIncomplete: 409,
    upload.UploadTooLarge: 413,
    upload.UploadChunkInvalid: 422,
    upload.UploadChecksumMismatch: 422,
    upload.UploadStorageError: 503,
}


def upload_error(exc: upload.UploadError) -> PortabilityApiError:
    """Map an upload failure to its safe API error (an offset mismatch names the offset)."""
    if isinstance(exc, upload.UploadOffsetMismatch):
        return conflict(exc.code, exc.message, expected_offset=exc.expected)
    extra: dict[str, Any] = {}
    if isinstance(exc, upload.UploadIncomplete):
        extra["received"] = exc.received
    return PortabilityApiError(_STATUS_BY_ERROR.get(type(exc), 422), exc.code, exc.message, extra)


def status_view(state: upload.UploadStatus) -> ImportUploadStatusResponse:
    return ImportUploadStatusResponse(
        job_id=str(state.job_id),
        received=state.received,
        total=state.total,
        complete=state.complete,
        sha256=state.sha256,
        max_chunk_bytes=settings.portability_upload_max_chunk_bytes,
        min_part_bytes=min(
            settings.portability_upload_min_part_bytes, settings.portability_upload_max_chunk_bytes
        ),
    )


async def create_upload(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    total_size: int,
    request_id: str | None,
) -> upload.UploadStatus:
    try:
        job = await upload.create_import_job(
            session, organization_id=organization_id, user_id=actor_user_id, total_size=total_size
        )
    except job_guard.JobAlreadyRunning as exc:
        raise conflict(
            "job_already_running",
            "A portability job is already running for this workspace.",
            job_id=str(exc.job_id),
        ) from exc
    except upload.UploadError as exc:
        raise upload_error(exc) from exc
    await audit.record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=audit.IMPORT_UPLOAD_STARTED,
        job=job,
        request_id=request_id,
        extra={"declared_size_bytes": total_size},
    )
    await session.commit()
    return await upload.get_status(session, organization_id, job.id)


async def append_chunk(
    session: AsyncSession,
    client: Any,
    *,
    organization_id: UUID,
    job_id: UUID,
    offset: int,
    data: bytes,
) -> upload.UploadStatus:
    try:
        state = await upload.append_chunk(
            session,
            client,
            organization_id=organization_id,
            job_id=job_id,
            offset=offset,
            data=data,
        )
    except upload.UploadError as exc:
        await session.rollback()
        raise upload_error(exc) from exc
    await session.commit()
    return state


async def finalize(
    session: AsyncSession,
    client: Any,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    job_id: UUID,
    total_size: int,
    sha256: str,
    request_id: str | None,
) -> upload.UploadStatus:
    try:
        state = await upload.finalize_upload(
            session,
            client,
            organization_id=organization_id,
            job_id=job_id,
            total_size=total_size,
            sha256=sha256,
        )
    except upload.UploadError as exc:
        # A checksum mismatch resets the upload; keep that state for the retry.
        await session.commit()
        raise upload_error(exc) from exc
    job = await load_job(session, organization_id, job_id, job_type="import")
    await audit.record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=audit.IMPORT_UPLOAD_FINALIZED,
        job=job,
        request_id=request_id,
        extra={"size_bytes": total_size},
    )
    await session.commit()
    return state


async def prepare_validation(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    job_id: UUID,
    request_id: str | None,
) -> WorkspacePortabilityJob:
    """Check the job can be validated now and record the request; the caller enqueues."""
    job = await load_job(session, organization_id, job_id, job_type="import")
    complete = bool(((job.progress_json or {}).get("upload") or {}).get("complete"))
    if not complete or job.status not in STARTABLE_STATUSES:
        raise conflict("import_not_validatable", "The upload must be complete before validation.")
    await audit.record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=audit.IMPORT_VALIDATE_REQUESTED,
        job=job,
        request_id=request_id,
    )
    await session.commit()
    await session.refresh(job)
    return job


def _applicable(job: WorkspacePortabilityJob) -> bool:
    """Whether apply may start: validated, or a failed or interrupted apply with a checkpoint."""
    if job.status == "validated":
        return True
    resumable = job.status in {"running", "failed"}
    return resumable and ApplyState.from_json(job.checkpoint_json).target_org is not None


async def prepare_apply(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID,
    job_id: UUID,
    mapping: dict[str, Any] | None,
    send_set_password_emails: bool,
    request_id: str | None,
    allow_existing: list[str] | None = None,
) -> WorkspacePortabilityJob:
    """Check the job and the mapping, store the apply options and record the request."""
    job = await load_job(session, organization_id, job_id, job_type="import")
    report = ImportValidationReport.model_validate(job.plan_json) if job.plan_json else None
    if report is None or not _applicable(job):
        raise conflict(
            "import_not_applicable", "The import must be validated before it is applied."
        )
    if not report.ok or report.route != "archive_v2":
        raise conflict("import_not_applicable", "The archive did not pass validation.")
    try:
        document = dict(mapping or {})
        if allow_existing:
            document["allow_existing"] = [*document.get("allow_existing", []), *allow_existing]
        options = ApplyOptions(
            mapping=parse_mapping(document),
            send_set_password_emails=send_set_password_emails,
            audience=OWNER_AUDIENCE,
        )
    except MappingError as exc:
        raise PortabilityApiError(422, "mapping_invalid", str(exc)) from exc
    job.parameters_json = attach_options(job.parameters_json, options)
    await audit.record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=audit.IMPORT_APPLY_REQUESTED,
        job=job,
        request_id=request_id,
        extra={
            "mapped_members": len(options.mapping.members),
            "allowed_existing": len(options.mapping.allow_existing),
            "send_set_password_emails": send_set_password_emails,
            "resume": job.status != "validated",
        },
    )
    await session.commit()
    await session.refresh(job)
    return job


def owner_report(job: WorkspacePortabilityJob) -> ImportValidationReport | None:
    """The stored report as an API caller may see it (never ``plan_json`` as stored)."""
    if not job.plan_json:
        return None
    return report_view(ImportValidationReport.model_validate(job.plan_json), OWNER_AUDIENCE)
