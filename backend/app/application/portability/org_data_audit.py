"""Audit events of the full organization export and import (R17-09).

Metadata is limited to ids, sizes, counts, stage names and the archive checksum. Never the
passphrase, a mapping, file names, object keys or any content.
"""

from __future__ import annotations

from typing import Any, Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.services.audit_service import AuditLogService
from app.models.portability import WorkspacePortabilityJob

RESOURCE_TYPE: Final[str] = "workspace_portability_job"
EXPORT_REQUESTED: Final[str] = "organization_data.export.requested"
EXPORT_DOWNLOADED: Final[str] = "organization_data.export.downloaded"
IMPORT_UPLOAD_STARTED: Final[str] = "organization_data.import.upload_started"
IMPORT_UPLOAD_FINALIZED: Final[str] = "organization_data.import.upload_finalized"
IMPORT_VALIDATE_REQUESTED: Final[str] = "organization_data.import.validate_requested"
IMPORT_APPLY_REQUESTED: Final[str] = "organization_data.import.apply_requested"
IMPORT_ROLLED_BACK: Final[str] = "organization_data.import.rolled_back"
JOB_CANCEL_REQUESTED: Final[str] = "organization_data.job.cancel_requested"
JOB_FAILED: Final[str] = "organization_data.job.failed"

_audit = AuditLogService()


def job_facts(job: WorkspacePortabilityJob) -> dict[str, Any]:
    """Safe facts of a job: kind, status, stage, sizes and the archive checksum."""
    return {
        "job_type": job.job_type,
        "kind": job.kind,
        "status": job.status,
        "stage": job.stage,
        "artifact_size_bytes": job.artifact_size_bytes,
        "archive_sha256": job.archive_sha256,
        "format_version": job.format_version,
    }


async def record(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID | None,
    action: str,
    job: WorkspacePortabilityJob,
    request_id: str | None,
    surface: str = "api",
    extra: dict[str, Any] | None = None,
) -> None:
    """Write one event; the caller commits. ``surface`` is ``api`` or ``cli``."""
    metadata = {**job_facts(job), "surface": surface, **(extra or {})}
    await _audit.record(
        session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action=action,
        resource_type=RESOURCE_TYPE,
        resource_id=job.id,
        request_id=request_id,
        metadata=metadata,
    )
