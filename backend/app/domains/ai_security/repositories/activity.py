"""Persistence of activity events and the per-organization engine state (R19-02)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState
from app.models.outbox import OutboxMessage

_PENDING = "pending"
_FAILED = "failed"


def _insert(session: AsyncSession, model: Any) -> Any:
    postgres = session.get_bind().dialect.name == "postgresql"
    return (pg_insert if postgres else sqlite_insert)(model)


class ActivityRepository:
    async def lock_state(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> AiSecurityEngineState | None:
        """The organization's state row, locked; ``None`` when another worker holds it.

        The lock orders all work of one organization: sequences are assigned and the
        cursor moves only under it.
        """
        await session.execute(
            _insert(session, AiSecurityEngineState)
            .values(organization_id=organization_id, last_sequence=0, processed_sequence=0)
            .on_conflict_do_nothing(index_elements=["organization_id"])
        )
        stmt = (
            select(AiSecurityEngineState)
            .where(AiSecurityEngineState.organization_id == organization_id)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def pending_rows(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        task_name: str,
        parked_from: datetime,
        limit: int,
    ) -> list[OutboxMessage]:
        """The oldest rows, locked. The caller holds the organization's state lock."""
        stmt = (
            select(OutboxMessage)
            .where(
                OutboxMessage.organization_id == organization_id,
                OutboxMessage.status == _PENDING,
                OutboxMessage.available_at >= parked_from,
                OutboxMessage.task_name == task_name,
            )
            .order_by(OutboxMessage.available_at, OutboxMessage.id)
            .limit(limit)
            # Without SKIP LOCKED: leaving out a locked row would store later events first.
            .with_for_update()
        )
        return list((await session.execute(stmt)).scalars().all())

    async def delete_rows(self, session: AsyncSession, row_ids: Sequence[UUID]) -> None:
        if row_ids:
            await session.execute(
                delete(OutboxMessage)
                .where(OutboxMessage.id.in_(row_ids))
                .execution_options(synchronize_session=False)
            )

    async def reject_rows(
        self, session: AsyncSession, row_ids: Sequence[UUID], *, error: str
    ) -> None:
        """Keep an unusable payload as ``failed`` for the operator; it is never retried."""
        if row_ids:
            await session.execute(
                update(OutboxMessage)
                .where(OutboxMessage.id.in_(row_ids))
                .values(status=_FAILED, last_error=error[:128], attempts=1)
                .execution_options(synchronize_session=False)
            )

    async def known_keys(
        self, session: AsyncSession, *, organization_id: UUID, keys: Sequence[str]
    ) -> set[str]:
        stmt = select(AiActivityEvent.idempotency_key).where(
            AiActivityEvent.organization_id == organization_id,
            AiActivityEvent.idempotency_key.in_(keys),
        )
        return set((await session.execute(stmt)).scalars().all())

    async def insert_events(self, session: AsyncSession, rows: list[dict[str, Any]]) -> None:
        if rows:
            await session.execute(insert(AiActivityEvent), rows)

    async def claim_waiting(
        self,
        session: AsyncSession,
        *,
        task_name: str,
        parked_from: datetime,
        now: datetime,
        lease_seconds: int,
        limit: int,
    ) -> tuple[list[UUID], datetime | None, datetime | None]:
        """Lease up to ``limit`` organizations with work, oldest first, and return them with
        the parked time of the oldest waiting activity and the time since when stored activity
        is not evaluated (cross-organization, maintenance session)."""
        waiting = (
            select(
                OutboxMessage.organization_id.label("organization_id"),
                func.min(OutboxMessage.available_at).label("oldest"),
            )
            .where(
                OutboxMessage.status == _PENDING,
                OutboxMessage.available_at >= parked_from,
                OutboxMessage.task_name == task_name,
            )
            .group_by(OutboxMessage.organization_id)
            .subquery()
        )
        oldest = await session.scalar(select(func.min(waiting.c.oldest)))
        state = AiSecurityEngineState
        behind = state.processed_sequence < state.last_sequence
        stalled = await session.scalar(select(func.min(state.updated_at)).where(behind))
        free = or_(
            state.dispatched_at.is_(None),
            state.dispatched_at < now - timedelta(seconds=lease_seconds),
        )
        rows = await session.execute(
            select(waiting.c.organization_id)
            .outerjoin(state, state.organization_id == waiting.c.organization_id)
            .where(free)
            .order_by(waiting.c.oldest)
            .limit(limit)
        )
        organizations = list(rows.scalars().all())
        # Ingested but not evaluated (a worker died between the two steps).
        if len(organizations) < limit:
            stored = await session.execute(
                select(state.organization_id)
                .where(behind, free)
                .order_by(state.updated_at)
                .limit(limit - len(organizations))
            )
            organizations += [item for item in stored.scalars() if item not in organizations]
        if not organizations:
            return [], oldest, stalled
        statement = _insert(session, state).values(
            [
                {
                    "organization_id": organization_id,
                    "last_sequence": 0,
                    "processed_sequence": 0,
                    "dispatched_at": now,
                }
                for organization_id in organizations
            ]
        )
        claimed = await session.execute(
            statement.on_conflict_do_update(
                index_elements=["organization_id"], set_={"dispatched_at": now}, where=free
            ).returning(state.organization_id)
        )
        won = set(claimed.scalars().all())
        return [item for item in organizations if item in won], oldest, stalled

    async def release(self, session: AsyncSession, *, organization_id: UUID) -> None:
        await session.execute(
            update(AiSecurityEngineState)
            .where(AiSecurityEngineState.organization_id == organization_id)
            .values(dispatched_at=None)
            .execution_options(synchronize_session=False)
        )
