"""Expired archive and upload cleanup (1.7.0, R17-03).

Selects ``full`` jobs past ``expires_at`` (or, without one, not updated for the retention
period) that are not queued or running, deletes every object
under the job prefix, clears the archive reference, and marks the job ``expired``. Idempotent:
deleting an object that is gone succeeds, and a job already ``expired`` is not selected again.
Cross-tenant by design (run it with a maintenance session).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.portability.services import archive_storage
from app.models.portability import WorkspacePortabilityJob

_logger = get_logger("portability.retention")
TERMINAL_STATUSES = ("completed", "failed", "validated", "validation_failed")


async def purge_expired(
    session: AsyncSession, client: Any, *, now: datetime | None = None
) -> dict[str, int]:
    """Delete the objects of expired jobs, at most one batch; the caller commits."""
    moment = now or datetime.now(UTC)
    stale_cutoff = moment - timedelta(seconds=settings.portability_job_stale_seconds)
    fallback_cutoff = moment - timedelta(days=settings.portability_archive_expiry_days)
    jobs = (
        (
            await session.execute(
                select(WorkspacePortabilityJob)
                .where(
                    WorkspacePortabilityJob.kind == "full",
                    or_(
                        WorkspacePortabilityJob.status.in_(TERMINAL_STATUSES),
                        # An import upload that was abandoned (never validated) holds parts.
                        and_(
                            WorkspacePortabilityJob.status == "queued",
                            WorkspacePortabilityJob.stage == "upload",
                        ),
                        # An import validation whose worker died holds the upload parts.
                        and_(
                            WorkspacePortabilityJob.job_type == "import",
                            WorkspacePortabilityJob.status == "running",
                            WorkspacePortabilityJob.updated_at <= stale_cutoff,
                        ),
                    ),
                    or_(
                        and_(
                            WorkspacePortabilityJob.expires_at.is_not(None),
                            WorkspacePortabilityJob.expires_at <= moment,
                        ),
                        # A job that ended without an expiry (for example a failed job that
                        # still holds an upload) is purged after the normal retention period.
                        and_(
                            WorkspacePortabilityJob.expires_at.is_(None),
                            WorkspacePortabilityJob.updated_at <= fallback_cutoff,
                        ),
                    ),
                )
                .order_by(WorkspacePortabilityJob.updated_at)
                .limit(settings.portability_retention_batch_size)
            )
        )
        .scalars()
        .all()
    )
    expired = deleted = failed = 0
    for job in jobs:
        try:
            deleted += await archive_storage.delete_job_objects(client, job.organization_id, job.id)
        except Exception as exc:
            failed += 1
            _logger.warning("portability.retention.delete_failed", error_type=type(exc).__name__)
            continue
        job.archive_object_key = None
        job.status = "expired"
        expired += 1
    return {"expired": expired, "objects_deleted": deleted, "failed": failed}
