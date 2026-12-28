"""One running full-archive job per organization (1.7.0, R17-03).

``claim_job_slot`` must run in the transaction that inserts the new job row. On PostgreSQL it
takes a transaction-scoped advisory lock keyed by the organization, so two concurrent
requests serialize; the second then sees the first job and is refused. A job that has not
been updated for ``PORTABILITY_JOB_STALE_SECONDS`` no longer blocks (a crashed worker must
not lock the organization out).
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.portability import WorkspacePortabilityJob

ACTIVE_STATUSES = ("queued", "running")
FULL_KIND = "full"


class JobAlreadyRunning(Exception):
    """The organization already has a queued or running full job."""

    def __init__(self, job_id: UUID) -> None:
        super().__init__("a portability job is already running for this organization")
        self.job_id = job_id


def advisory_key(organization_id: UUID) -> int:
    """A stable signed 64-bit key for ``pg_advisory_xact_lock``."""
    digest = hashlib.sha256(b"portability-job:" + organization_id.bytes).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def find_active_job(
    session: AsyncSession, organization_id: UUID, *, now: datetime | None = None
) -> UUID | None:
    cutoff = (now or datetime.now(UTC)) - timedelta(seconds=settings.portability_job_stale_seconds)
    row = (
        await session.execute(
            select(WorkspacePortabilityJob.id)
            .where(
                WorkspacePortabilityJob.organization_id == organization_id,
                WorkspacePortabilityJob.kind == FULL_KIND,
                WorkspacePortabilityJob.status.in_(ACTIVE_STATUSES),
                WorkspacePortabilityJob.updated_at > cutoff,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return row


async def claim_job_slot(
    session: AsyncSession, organization_id: UUID, *, now: datetime | None = None
) -> None:
    """Raise ``JobAlreadyRunning`` when a full job is active; otherwise the caller may insert."""
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": advisory_key(organization_id)}
        )
    existing = await find_active_job(session, organization_id, now=now)
    if existing is not None:
        raise JobAlreadyRunning(existing)


async def count_running_jobs(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Running full jobs across the instance, for the global concurrency cap.

    A job not updated within the stale window (crashed worker) is not counted. Workers must
    touch ``updated_at`` whenever they write progress or a checkpoint.
    """
    cutoff = (now or datetime.now(UTC)) - timedelta(seconds=settings.portability_job_stale_seconds)
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(WorkspacePortabilityJob)
                .where(
                    WorkspacePortabilityJob.kind == FULL_KIND,
                    WorkspacePortabilityJob.status == "running",
                    WorkspacePortabilityJob.updated_at > cutoff,
                )
            )
        ).scalar_one()
    )


async def may_start(session: AsyncSession, *, now: datetime | None = None) -> bool:
    """Whether the instance-wide cap ``PORTABILITY_MAX_CONCURRENT_JOBS`` leaves room."""
    return await count_running_jobs(session, now=now) < settings.portability_max_concurrent_jobs
