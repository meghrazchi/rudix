"""Storage of automations. Every tenant query filters by organization; ``list_due`` and
``organizations_with_waiting_runs`` serve the beat task in a maintenance session and return
IDs only."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.services.org_lifecycle import organization_is_active_clause
from app.models.automation import (
    Automation,
    AutomationRun,
    AutomationRunStatus,
    AutomationStatus,
    AutomationTrigger,
)


async def get(
    session: AsyncSession, *, organization_id: UUID, automation_id: UUID, lock: bool = False
) -> Automation | None:
    query = select(Automation).where(
        Automation.organization_id == organization_id, Automation.id == automation_id
    )
    if lock:
        query = query.with_for_update()
    result = await session.execute(query.execution_options(populate_existing=True))
    return result.scalar_one_or_none()


async def patch(
    session: AsyncSession,
    *,
    organization_id: UUID,
    automation_id: UUID,
    values: dict[str, Any],
    expected: dict[str, Any] | None = None,
) -> bool:
    """Update the row if its columns still hold ``expected``; the claim of a planned time."""
    query = update(Automation).where(
        Automation.organization_id == organization_id, Automation.id == automation_id
    )
    for name, value in (expected or {}).items():
        query = query.where(getattr(Automation, name) == value)
    result = await session.execute(
        query.values(**values).execution_options(synchronize_session=False)
    )
    return bool(getattr(result, "rowcount", 0))


async def list_due(session: AsyncSession, *, now: datetime, limit: int) -> list[tuple[UUID, UUID]]:
    """Due automations; every organization gets its first before any gets its second."""
    turn = (
        func.row_number()
        .over(partition_by=Automation.organization_id, order_by=Automation.next_run_at)
        .label("turn")
    )
    due = (
        select(Automation.organization_id, Automation.id, Automation.next_run_at, turn)
        .where(
            Automation.status == AutomationStatus.active.value,
            Automation.next_run_at <= now,
            organization_is_active_clause(Automation.organization_id),
        )
        .subquery()
    )
    rows = await session.execute(
        select(due.c.organization_id, due.c.id).order_by(due.c.turn, due.c.next_run_at).limit(limit)
    )
    return [(row[0], row[1]) for row in rows.all()]


async def organizations_with_waiting_runs(
    session: AsyncSession, *, now: datetime, limit: int
) -> list[UUID]:
    """Organizations with a queued run whose time has come, or a run whose lease ended."""
    waiting = (AutomationRun.status == AutomationRunStatus.queued.value) & (
        AutomationRun.retry_at <= now
    )
    lost = (AutomationRun.status == AutomationRunStatus.running.value) & (
        AutomationRun.lease_expires_at <= now
    )
    rows = await session.execute(
        select(AutomationRun.organization_id, func.min(AutomationRun.planned_for).label("first"))
        .where(waiting | lost, organization_is_active_clause(AutomationRun.organization_id))
        .group_by(AutomationRun.organization_id)
        .order_by("first")
        .limit(limit)
    )
    return [row[0] for row in rows.all()]


async def list_event_automations(
    session: AsyncSession, *, organization_id: UUID, recipe_keys: list[str]
) -> list[Automation]:
    rows = await session.execute(
        select(Automation).where(
            Automation.organization_id == organization_id,
            Automation.status == AutomationStatus.active.value,
            Automation.trigger_type == AutomationTrigger.event.value,
            Automation.recipe_key.in_(recipe_keys),
        )
    )
    return list(rows.scalars().all())


async def has_event_automation(
    session: AsyncSession, *, organization_id: UUID, recipe_keys: list[str]
) -> bool:
    row = await session.execute(
        select(Automation.id)
        .where(
            Automation.organization_id == organization_id,
            Automation.status == AutomationStatus.active.value,
            Automation.trigger_type == AutomationTrigger.event.value,
            Automation.recipe_key.in_(recipe_keys),
        )
        .limit(1)
    )
    return row.first() is not None


async def count_active(
    session: AsyncSession, *, organization_id: UUID, owner_id: UUID | None = None
) -> int:
    query = (
        select(func.count())
        .select_from(Automation)
        .where(
            Automation.organization_id == organization_id,
            Automation.status == AutomationStatus.active.value,
        )
    )
    if owner_id is not None:
        query = query.where(Automation.owner_id == owner_id)
    return int((await session.execute(query)).scalar_one())


async def list_own(
    session: AsyncSession, *, organization_id: UUID, owner_id: UUID, limit: int = 500
) -> list[Automation]:
    rows = await session.execute(
        select(Automation)
        .where(
            Automation.organization_id == organization_id,
            Automation.owner_id == owner_id,
            Automation.status != AutomationStatus.draft.value,
        )
        .order_by(Automation.created_at.desc(), Automation.id)
        .limit(limit)
    )
    return list(rows.scalars().all())
