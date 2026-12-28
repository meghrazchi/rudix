"""The topic step of the engine: its cursor, its lease, and the topics of events (R19-05).

``updated_at`` of the state row measures how long stored activity waits for its evaluation, so
this step always leaves it as it is.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.detectors.base import EventFact
from app.domains.ai_security.repositories.windows import Bound, Scope, WindowRepository
from app.domains.ai_security.schemas.activity import MAX_TOPIC_IDS
from app.models.ai_activity import ActivityKind, AiActivityEvent, AiSecurityEngineState

_STATE = AiSecurityEngineState
_EVERY_KIND = frozenset(kind.value for kind in ActivityKind)
_ALWAYS = datetime(1970, 1, 1, tzinfo=UTC)
_windows = WindowRepository()


class TopicRepository:
    async def cursor(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> tuple[int, int] | None:
        """``(last event with topics done, last evaluated event)``."""
        row = (
            await session.execute(
                select(_STATE.topics_sequence, _STATE.processed_sequence).where(
                    _STATE.organization_id == organization_id
                )
            )
        ).one_or_none()
        return (row[0], row[1]) if row is not None else None

    async def _set(self, session: AsyncSession, organization_id: UUID, **values: Any) -> None:
        await session.execute(
            update(_STATE)
            .where(_STATE.organization_id == organization_id)
            .values(updated_at=_STATE.updated_at, **values)
            .execution_options(synchronize_session=False)
        )

    async def move(self, session: AsyncSession, *, organization_id: UUID, sequence: int) -> None:
        await self._set(session, organization_id, topics_sequence=sequence)

    async def release(self, session: AsyncSession, *, organization_id: UUID) -> None:
        await self._set(session, organization_id, topics_dispatched_at=None)

    async def claim_untagged(
        self, session: AsyncSession, *, now: datetime, lease_seconds: int, limit: int
    ) -> tuple[int, list[UUID]]:
        """Number of waiting events, and up to ``limit`` leased organizations, the longest ago
        served first (cross-organization, maintenance session)."""
        behind = _STATE.topics_sequence < _STATE.processed_sequence
        waiting = await session.scalar(
            select(func.sum(_STATE.processed_sequence - _STATE.topics_sequence)).where(behind)
        )
        if not waiting:
            return 0, []
        rows = await session.execute(
            select(_STATE.organization_id)
            .where(
                behind,
                or_(
                    _STATE.topics_dispatched_at.is_(None),
                    _STATE.topics_dispatched_at < now - timedelta(seconds=lease_seconds),
                ),
            )
            .order_by(_STATE.topics_dispatched_at.asc().nulls_first(), _STATE.updated_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        organizations = list(rows.scalars().all())
        if organizations:
            await session.execute(
                update(_STATE)
                .where(_STATE.organization_id.in_(organizations))
                .values(topics_dispatched_at=now, updated_at=_STATE.updated_at)
                .execution_options(synchronize_session=False)
            )
        return int(waiting), organizations

    async def store(
        self, session: AsyncSession, *, organization_id: UUID, events: Sequence[EventFact]
    ) -> None:
        for event in events:
            await session.execute(
                update(AiActivityEvent)
                .where(
                    AiActivityEvent.organization_id == organization_id,
                    AiActivityEvent.id == event.id,
                    # Names the partition.
                    AiActivityEvent.occurred_at == event.occurred_at,
                )
                .values(
                    restricted_topic_ids=_strings(event.restricted_topic_ids),
                    high_confidence_topic_ids=_strings(event.high_confidence_topic_ids),
                )
                .execution_options(synchronize_session=False)
            )

    async def of_sessions(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        session_ids: Collection[UUID],
        before_sequence: int,
    ) -> dict[UUID, tuple[set[UUID], set[UUID]]]:
        """Topics on the stored events of chat sessions, however old they are."""
        if not session_ids:
            return {}
        scope = Scope(
            organization_id=organization_id,
            subject="session",
            bounds=tuple(Bound(item, since=_ALWAYS, after_sequence=0) for item in session_ids),
            kinds=_EVERY_KIND,
            before_sequence=before_sequence,
        )
        every, high = [
            await _windows.last_seen(session, scope, name, per_subject=MAX_TOPIC_IDS)
            for name in ("restricted_topic_ids", "high_confidence_topic_ids")
        ]
        return {item: (set(every.get(item, ())), set(high.get(item, ()))) for item in session_ids}


def _strings(values: Collection[UUID]) -> list[str]:
    return [str(value) for value in sorted(values)][:MAX_TOPIC_IDS]
