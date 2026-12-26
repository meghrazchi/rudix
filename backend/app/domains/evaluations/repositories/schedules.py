"""Storage of evaluation schedules. Every tenant query filters by organization; the two
``list_*`` queries of the beat task run in a maintenance session and return ids only."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.services.org_lifecycle import organization_is_active_clause
from app.models.enums import EvaluationRunStatus
from app.models.evaluation import EvaluationRun
from app.models.evaluation_schedule import EvaluationSchedule
from app.models.organization import Organization

_OPEN = (
    EvaluationRunStatus.queued.value,
    EvaluationRunStatus.running.value,
    EvaluationRunStatus.cancelling.value,
)


async def get(
    session: AsyncSession, *, organization_id: UUID, schedule_id: UUID
) -> EvaluationSchedule | None:
    result = await session.execute(
        select(EvaluationSchedule)
        .where(
            EvaluationSchedule.organization_id == organization_id,
            EvaluationSchedule.id == schedule_id,
        )
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def list_page(
    session: AsyncSession, *, organization_id: UUID, after_id: UUID | None, limit: int
) -> list[EvaluationSchedule]:
    query = select(EvaluationSchedule).where(EvaluationSchedule.organization_id == organization_id)
    if after_id is not None:
        query = query.where(EvaluationSchedule.id > after_id)
    result = await session.execute(query.order_by(EvaluationSchedule.id).limit(limit))
    return list(result.scalars().all())


async def count_for_update(session: AsyncSession, *, organization_id: UUID) -> int:
    """The organization's schedules, holding its row so two creations cannot both pass."""
    await session.execute(
        select(Organization.id).where(Organization.id == organization_id).with_for_update()
    )
    result = await session.execute(
        select(func.count())
        .select_from(EvaluationSchedule)
        .where(EvaluationSchedule.organization_id == organization_id)
    )
    return int(result.scalar_one())


async def patch(
    session: AsyncSession,
    *,
    organization_id: UUID,
    schedule_id: UUID,
    values: dict[str, Any],
    expected: dict[str, Any] | None = None,
) -> bool:
    """Update the row if its columns still hold ``expected``; the claim of a tick."""
    query = update(EvaluationSchedule).where(
        EvaluationSchedule.organization_id == organization_id,
        EvaluationSchedule.id == schedule_id,
    )
    for name, value in (expected or {}).items():
        query = query.where(getattr(EvaluationSchedule, name) == value)
    result = await session.execute(query.values(**values))
    return bool(getattr(result, "rowcount", 0))


async def list_due(session: AsyncSession, *, now: datetime, limit: int) -> list[tuple[UUID, UUID]]:
    result = await session.execute(
        select(EvaluationSchedule.organization_id, EvaluationSchedule.id)
        .where(
            EvaluationSchedule.enabled.is_(True),
            EvaluationSchedule.next_run_at <= now,
            organization_is_active_clause(EvaluationSchedule.organization_id),
        )
        .order_by(EvaluationSchedule.next_run_at)
        .limit(limit)
    )
    return [(row[0], row[1]) for row in result.all()]


async def list_to_report(session: AsyncSession, *, limit: int) -> list[tuple[UUID, UUID]]:
    """Schedules whose started run has ended and was not yet checked."""
    result = await session.execute(
        select(EvaluationSchedule.organization_id, EvaluationSchedule.id)
        .join(EvaluationRun, EvaluationRun.id == EvaluationSchedule.notify_run_id)
        .where(
            EvaluationRun.status.not_in(_OPEN),
            organization_is_active_clause(EvaluationSchedule.organization_id),
        )
        # A row whose report failed is touched again, so it goes to the back of the queue.
        .order_by(EvaluationSchedule.updated_at, EvaluationSchedule.id)
        .limit(limit)
    )
    return [(row[0], row[1]) for row in result.all()]


async def is_run_open(session: AsyncSession, *, organization_id: UUID, run_id: UUID) -> bool:
    result = await session.execute(
        select(EvaluationRun.status).where(
            EvaluationRun.organization_id == organization_id, EvaluationRun.id == run_id
        )
    )
    return result.scalar_one_or_none() in _OPEN
