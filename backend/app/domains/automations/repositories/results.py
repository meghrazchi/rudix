"""Storage of results. Every query filters by organization and by the person the result is
for; which parts a person may see is decided in ``application/automations/results.py``."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.automation import Automation
from app.models.automation_result import (
    AutomationResult,
    AutomationResultKind,
    AutomationResultPart,
    AutomationResultRead,
    AutomationResultSource,
)

_NO_READ = ~(
    select(AutomationResultRead.result_id)
    .where(
        AutomationResultRead.result_id == AutomationResult.id,
        AutomationResultRead.user_id == AutomationResult.owner_id,
    )
    .exists()
)


def _own(organization_id: UUID, user_id: UUID) -> Select[tuple[AutomationResult, Automation]]:
    """After a take over the results of the earlier owner belong to nobody."""
    return (
        select(AutomationResult, Automation)
        .join(Automation, Automation.id == AutomationResult.automation_id)
        .where(
            AutomationResult.organization_id == organization_id,
            AutomationResult.owner_id == user_id,
            Automation.owner_id == user_id,
        )
    )


async def get_own(
    session: AsyncSession, *, organization_id: UUID, user_id: UUID, result_id: UUID
) -> tuple[AutomationResult, Automation] | None:
    row = (
        await session.execute(
            _own(organization_id, user_id).where(AutomationResult.id == result_id)
        )
    ).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def list_own(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    limit: int,
    unread: bool = False,
    automation_id: UUID | None = None,
    before: tuple[datetime, UUID] | None = None,
) -> list[tuple[AutomationResult, Automation]]:
    """Newest first, without previews. ``unread``: news the person has not opened."""
    query = _own(organization_id, user_id).where(
        AutomationResult.kind != AutomationResultKind.preview.value
    )
    if unread:
        query = query.where(AutomationResult.kind == AutomationResultKind.news.value, _NO_READ)
    if automation_id is not None:
        query = query.where(AutomationResult.automation_id == automation_id)
    if before is not None:
        at, result_id = before
        query = query.where(
            or_(
                AutomationResult.created_at < at,
                and_(AutomationResult.created_at == at, AutomationResult.id < result_id),
            )
        )
    rows = await session.execute(
        query.order_by(AutomationResult.created_at.desc(), AutomationResult.id.desc()).limit(limit)
    )
    return [(row[0], row[1]) for row in rows.all()]


async def count_unread(session: AsyncSession, *, organization_id: UUID, user_id: UUID) -> int:
    query = _own(organization_id, user_id).where(
        AutomationResult.kind == AutomationResultKind.news.value, _NO_READ
    )
    total = await session.execute(
        select(func.count()).select_from(query.with_only_columns(AutomationResult.id).subquery())
    )
    return int(total.scalar_one())


async def parts_with_sources(
    session: AsyncSession, *, organization_id: UUID, result_id: UUID
) -> list[tuple[AutomationResultPart, list[UUID]]]:
    parts = list(
        (
            await session.execute(
                select(AutomationResultPart)
                .where(
                    AutomationResultPart.organization_id == organization_id,
                    AutomationResultPart.result_id == result_id,
                )
                .order_by(AutomationResultPart.position)
            )
        )
        .scalars()
        .all()
    )
    sources: dict[UUID, list[UUID]] = {part.id: [] for part in parts}
    rows = await session.execute(
        select(AutomationResultSource.part_id, AutomationResultSource.document_id).where(
            AutomationResultSource.organization_id == organization_id,
            AutomationResultSource.part_id.in_(sources),
        )
    )
    for part_id, document_id in rows.all():
        sources[part_id].append(document_id)
    return [(part, sources[part.id]) for part in parts]


async def reads(
    session: AsyncSession, *, user_id: UUID, result_ids: Iterable[UUID]
) -> dict[UUID, AutomationResultRead]:
    rows = await session.execute(
        select(AutomationResultRead).where(
            AutomationResultRead.user_id == user_id,
            AutomationResultRead.result_id.in_(list(result_ids)),
        )
    )
    return {row.result_id: row for row in rows.scalars().all()}


async def never_opened(
    session: AsyncSession, *, organization_id: UUID, automation_ids: Sequence[UUID], last: int
) -> set[UUID]:
    """Automations whose ``last`` newest results with news were all not opened."""
    turn = (
        func.row_number()
        .over(
            partition_by=AutomationResult.automation_id,
            order_by=(AutomationResult.created_at.desc(), AutomationResult.id.desc()),
        )
        .label("turn")
    )
    newest = (
        select(
            AutomationResult.automation_id.label("automation_id"),
            AutomationResultRead.result_id.label("opened"),
            turn,
        )
        .outerjoin(
            AutomationResultRead,
            and_(
                AutomationResultRead.result_id == AutomationResult.id,
                AutomationResultRead.user_id == AutomationResult.owner_id,
            ),
        )
        .where(
            AutomationResult.organization_id == organization_id,
            AutomationResult.automation_id.in_(automation_ids),
            AutomationResult.kind == AutomationResultKind.news.value,
        )
        .subquery()
    )
    rows = await session.execute(
        select(newest.c.automation_id)
        .where(newest.c.turn <= last)
        .group_by(newest.c.automation_id)
        .having(func.count() == last, func.count(newest.c.opened) == 0)
    )
    return set(rows.scalars().all())
