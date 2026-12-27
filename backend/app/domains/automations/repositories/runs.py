"""Storage of runs: one per planned time, owned by the worker that holds the lease."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.automation import (
    LIVE_RUN_STATUSES,
    Automation,
    AutomationRun,
    AutomationRunKind,
    AutomationRunStatus,
)

_MANUAL_KINDS = (AutomationRunKind.manual.value, AutomationRunKind.preview.value)


async def get(
    session: AsyncSession, *, organization_id: UUID, run_id: UUID, lock: bool = False
) -> AutomationRun | None:
    query = select(AutomationRun).where(
        AutomationRun.organization_id == organization_id, AutomationRun.id == run_id
    )
    if lock:
        query = query.with_for_update()
    result = await session.execute(query.execution_options(populate_existing=True))
    return result.scalar_one_or_none()


async def live_run_id(
    session: AsyncSession, *, organization_id: UUID, automation_id: UUID
) -> UUID | None:
    result = await session.execute(
        select(AutomationRun.id)
        .where(
            AutomationRun.organization_id == organization_id,
            AutomationRun.automation_id == automation_id,
            AutomationRun.status.in_(LIVE_RUN_STATUSES),
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


async def running_owners(session: AsyncSession, *, organization_id: UUID) -> list[UUID | None]:
    """The owner of each run in progress; its length is the load of the organization."""
    rows = await session.execute(
        select(Automation.owner_id)
        .join(AutomationRun, AutomationRun.automation_id == Automation.id)
        .where(
            AutomationRun.organization_id == organization_id,
            AutomationRun.status == AutomationRunStatus.running.value,
        )
    )
    return list(rows.scalars().all())


async def list_waiting(
    session: AsyncSession, *, organization_id: UUID, now: datetime, limit: int
) -> list[tuple[AutomationRun, UUID | None]]:
    """Queued runs whose time has come with their owners: people who wait first."""
    rows = await session.execute(
        select(AutomationRun, Automation.owner_id)
        .join(Automation, Automation.id == AutomationRun.automation_id)
        .where(
            AutomationRun.organization_id == organization_id,
            AutomationRun.status == AutomationRunStatus.queued.value,
            AutomationRun.retry_at <= now,
        )
        .order_by(AutomationRun.kind.not_in(_MANUAL_KINDS), AutomationRun.planned_for)
        .limit(limit)
        .execution_options(populate_existing=True)
    )
    return [(row[0], row[1]) for row in rows.all()]


async def list_lost(
    session: AsyncSession, *, organization_id: UUID, now: datetime
) -> list[AutomationRun]:
    rows = await session.execute(
        select(AutomationRun)
        .where(
            AutomationRun.organization_id == organization_id,
            AutomationRun.status == AutomationRunStatus.running.value,
            AutomationRun.lease_expires_at <= now,
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def count_manual(
    session: AsyncSession, *, organization_id: UUID, owner_id: UUID, since: datetime
) -> int:
    """Previews and "Run now" of a person since ``since``."""
    result = await session.execute(
        select(func.count())
        .select_from(AutomationRun)
        .join(Automation, Automation.id == AutomationRun.automation_id)
        .where(
            AutomationRun.organization_id == organization_id,
            Automation.owner_id == owner_id,
            AutomationRun.kind.in_(_MANUAL_KINDS),
            AutomationRun.planned_for > since,
        )
    )
    return int(result.scalar_one())
