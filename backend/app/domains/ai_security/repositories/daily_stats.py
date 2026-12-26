"""Reads and writes of ``ai_security_daily_stats`` (R19-08); all scoped to one organization.

``count`` columns only grow under the organization's engine lock, in the transaction that also
moves the cursor, so a redelivered or killed task cannot count twice.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, case, delete, exists, func, or_, select, true, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.json_lists import json_elements
from app.domains.ai_security.schemas.activity import as_uuid
from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState
from app.models.ai_content import ConfidenceBand, ContentDetector, ContentDetectorKind
from app.models.ai_security import AiSecurityIssue
from app.models.ai_security_stats import COUNTED, AiSecurityDailyStat, StatMetric
from app.models.feature_flags import OrgFeatureFlagOverride
from app.models.outbox import OutboxMessage

# Kinds whose topics are counted: an answer, or content that goes somewhere. The question and
# the retrieval of the same answer carry the same topics and would count it three times.
COUNTED_KINDS = frozenset({"generate", "tool_write", "tool_delete", "send", "share"})
_ROWS_PER_INSERT = 1000


@dataclass(frozen=True)
class StatKey:
    day: date
    metric: StatMetric
    source: str | None = None
    policy_id: UUID | None = None
    threat_type: str | None = None
    topic_id: UUID | None = None
    confidence: str | None = None

    @property
    def slot(self) -> str:
        parts = (self.source, self.policy_id, self.threat_type, self.topic_id, self.confidence)
        return ":".join([self.metric.value, *("" if item is None else str(item) for item in parts)])


def utc_day(at: datetime) -> date:
    return (at.astimezone(UTC) if at.tzinfo else at).date()


def _bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=UTC)
    return start, start + timedelta(days=1)


def _insert(session: AsyncSession) -> Any:
    postgres = session.get_bind().dialect.name == "postgresql"
    return (pg_insert if postgres else sqlite_insert)(AiSecurityDailyStat)


def _row(organization_id: UUID, key: StatKey, amount: int) -> dict[str, Any]:
    return {
        "id": uuid4(),
        "organization_id": organization_id,
        "day": key.day,
        "metric": key.metric.value,
        "slot": key.slot,
        "source": key.source,
        "policy_id": key.policy_id,
        "threat_type": key.threat_type,
        "topic_id": key.topic_id,
        "confidence": key.confidence,
        "count": amount,
    }


class DailyStatsRepository:
    async def add(
        self, session: AsyncSession, *, organization_id: UUID, counts: Mapping[StatKey, int]
    ) -> None:
        """Add to the counts. The caller holds the organization's state lock."""
        rows = [_row(organization_id, key, amount) for key, amount in counts.items() if amount]
        if not rows:
            return
        statement = _insert(session).values(rows)
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=["organization_id", "day", "slot"],
                set_={
                    "count": AiSecurityDailyStat.count + statement.excluded.count,
                    "updated_at": func.now(),
                },
            )
        )

    async def mark(
        self,
        session: AsyncSession,
        *,
        organization_ids: Iterable[UUID],
        metric: StatMetric,
        days: Iterable[date],
    ) -> None:
        """Note that the organizations were watched on these days; repeating it changes nothing."""
        keys = [StatKey(day, metric) for day in days]
        rows = [_row(item, key, 1) for item in organization_ids for key in keys]
        for start in range(0, len(rows), _ROWS_PER_INSERT):
            await session.execute(
                _insert(session)
                .values(rows[start : start + _ROWS_PER_INSERT])
                .on_conflict_do_nothing(index_elements=["organization_id", "day", "slot"])
            )

    async def issues_of_day(
        self, session: AsyncSession, *, organization_id: UUID, day: date
    ) -> Counter[StatKey]:
        issue = AiSecurityIssue
        start, end = _bounds(day)
        rows = await session.execute(
            select(issue.source, issue.policy_id, issue.threat_type, func.count())
            .where(
                issue.organization_id == organization_id,
                issue.created_at >= start,
                issue.created_at < end,
            )
            .group_by(issue.source, issue.policy_id, issue.threat_type)
        )
        return Counter(
            {
                StatKey(
                    day,
                    StatMetric.issues_opened,
                    source=source,
                    policy_id=policy_id,
                    threat_type=threat_type,
                ): amount
                for source, policy_id, threat_type, amount in rows.all()
            }
        )

    async def topics_of_day(
        self, session: AsyncSession, *, organization_id: UUID, day: date, up_to: int
    ) -> Counter[StatKey]:
        """``up_to``: the topic cursor. Later events are added when their topics are found."""
        every = await self._topic_events(
            session, organization_id, day, up_to, AiActivityEvent.restricted_topic_ids
        )
        high = await self._topic_events(
            session, organization_id, day, up_to, AiActivityEvent.high_confidence_topic_ids
        )
        found: Counter[StatKey] = Counter()
        for topic_id, amount in every.items():
            certain = min(high.get(topic_id, 0), amount)
            found[topic_key(day, topic_id, high=True)] = certain
            found[topic_key(day, topic_id, high=False)] = amount - certain
        return +found

    async def _topic_events(
        self, session: AsyncSession, organization_id: UUID, day: date, up_to: int, column: Any
    ) -> dict[UUID, int]:
        event = AiActivityEvent
        element = json_elements(session, column)
        start, end = _bounds(day)
        rows = await session.execute(
            select(element.c.value, func.count(event.id.distinct()))
            .select_from(event)
            .join(element, true())
            .where(
                event.organization_id == organization_id,
                event.occurred_at >= start,
                event.occurred_at < end,
                event.sequence <= up_to,
                event.kind.in_(COUNTED_KINDS),
                func.json_array_length(event.restricted_topic_ids) > 0,
            )
            .group_by(element.c.value)
        )
        return {topic: amount for value, amount in rows.all() if (topic := as_uuid(value))}

    async def replace_day(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        day: date,
        counts: Mapping[StatKey, int],
    ) -> int:
        """Set the counts of a day to ``counts``; return how many rows were wrong."""
        stat = AiSecurityDailyStat
        mine = (stat.organization_id == organization_id, stat.day == day)
        rows = await session.execute(
            select(stat.slot, stat.count).where(*mine, stat.metric.in_(COUNTED))
        )
        stored = {slot: amount for slot, amount in rows.all()}
        wanted = {key.slot: key for key in counts}
        gone = [slot for slot in stored if slot not in wanted]
        if gone:
            await session.execute(
                delete(stat)
                .where(*mine, stat.slot.in_(gone))
                .execution_options(synchronize_session=False)
            )
        missing = {}
        changed = 0
        for slot, key in wanted.items():
            if slot not in stored:
                missing[key] = counts[key]
            elif stored[slot] != counts[key]:
                changed += 1
                await session.execute(
                    update(stat)
                    .where(*mine, stat.slot == slot)
                    .values(count=counts[key])
                    .execution_options(synchronize_session=False)
                )
        await self.add(session, organization_id=organization_id, counts=missing)
        return len(gone) + changed + len(missing)

    async def organizations(
        self, session: AsyncSession, *, after: UUID | None, limit: int
    ) -> list[UUID]:
        """Organizations with an engine, by id (cross-organization, maintenance session)."""
        column = AiSecurityEngineState.organization_id
        stmt = select(column).order_by(column).limit(limit)
        if after is not None:
            stmt = stmt.where(column > after)
        return list((await session.execute(stmt)).scalars().all())

    async def quiet(
        self,
        session: AsyncSession,
        *,
        organization_ids: list[UUID],
        flag_name: str,
        default: bool,
        task_name: str,
        parked_from: datetime,
        topics: bool,
    ) -> list[UUID]:
        """Those with the flag on where nothing waits: the engine has seen everything.

        ``topics`` asks the same of the topic step, which also needs an enabled topic.
        """
        state, own, waiting = AiSecurityEngineState, OrgFeatureFlagOverride, OutboxMessage
        where = [
            state.organization_id.in_(organization_ids),
            case((own.enabled.is_not(None), own.enabled), else_=default),
            state.processed_sequence == state.last_sequence,
            ~exists().where(
                waiting.organization_id == state.organization_id,
                waiting.status == "pending",
                waiting.available_at >= parked_from,
                waiting.task_name == task_name,
            ),
        ]
        if topics:
            where += [
                state.topics_sequence == state.processed_sequence,
                exists().where(
                    ContentDetector.organization_id == state.organization_id,
                    ContentDetector.kind == ContentDetectorKind.topic.value,
                    ContentDetector.enabled,
                ),
            ]
        rows = await session.execute(
            select(state.organization_id)
            .outerjoin(
                own,
                and_(own.organization_id == state.organization_id, own.flag_name == flag_name),
            )
            .where(*where)
        )
        return list(rows.scalars().all())

    async def purge(
        self, session: AsyncSession, *, organization_id: UUID, before: date, limit: int
    ) -> int:
        stat = AiSecurityDailyStat
        ids = (
            (
                await session.execute(
                    select(stat.id)
                    .where(stat.organization_id == organization_id, stat.day < before)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if ids:
            await session.execute(
                delete(stat)
                .where(stat.organization_id == organization_id, stat.id.in_(ids))
                .execution_options(synchronize_session=False)
            )
        return len(ids)

    async def watched_days(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        first: date,
        last: date,
        metric: StatMetric,
        marker: StatMetric,
    ) -> set[date]:
        """Days with the marker, or with a count, which nothing else can have written."""
        stat = AiSecurityDailyStat
        rows = await session.execute(
            select(stat.day)
            .where(
                stat.organization_id == organization_id,
                stat.day.between(first, last),
                or_(stat.metric == marker, stat.metric == metric),
            )
            .distinct()
        )
        return set(rows.scalars().all())

    async def totals(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        first: date,
        last: date,
        metric: StatMetric,
        by: tuple[str, ...],
    ) -> list[tuple[Any, ...]]:
        """``(*by, sum)`` over the period; one row per combination."""
        stat = AiSecurityDailyStat
        columns = [getattr(stat, name) for name in by]
        rows = await session.execute(
            select(*columns, func.sum(stat.count))
            .where(
                stat.organization_id == organization_id,
                stat.day.between(first, last),
                stat.metric == metric,
            )
            .group_by(*columns)
        )
        return [(*row[:-1], int(row[-1])) for row in rows.all()]


def topic_key(day: date, topic_id: UUID, *, high: bool) -> StatKey:
    band = ConfidenceBand.high if high else ConfidenceBand.medium
    return StatKey(day, StatMetric.topic_detected, topic_id=topic_id, confidence=band.value)
