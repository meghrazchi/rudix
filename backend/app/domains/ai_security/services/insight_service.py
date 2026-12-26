"""Builds the insight series from the daily counts (R19-08); reads only, one organization."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.repositories.daily_stats import DailyStatsRepository, utc_day
from app.domains.ai_security.schemas.insights import (
    AgentsResponse,
    DayState,
    SourceIssues,
    SourcePolicy,
    TopicDay,
    TopicsResponse,
    TopicTotal,
    TrendDay,
    TrendsResponse,
)
from app.models.ai_content import ConfidenceBand, ContentDetector
from app.models.ai_security import AiSecurityPolicy, DetectorKey, IssueSource, ThreatType
from app.models.ai_security_stats import StatMetric

MAX_TOPICS = 20
_HIGH, _MEDIUM = ConfidenceBand.high.value, ConfidenceBand.medium.value


class _Series:
    """The days of a period, and which of them were watched."""

    def __init__(self, days: int, now: datetime | None) -> None:
        self.last = utc_day(now or datetime.now(UTC))
        self.first = self.last - timedelta(days=days - 1)
        self.days = [self.first + timedelta(days=offset) for offset in range(days)]
        self.watched: set[date] = set()

    @property
    def range(self) -> dict[str, date]:
        return {"first": self.first, "last": self.last}

    def period(self) -> dict[str, Any]:
        return {
            "first_day": self.first,
            "last_day": self.last,
            "days_without_data": sum(day not in self.watched for day in self.days),
        }


class InsightService:
    def __init__(self) -> None:
        self._stats = DailyStatsRepository()

    async def _series(
        self,
        session: AsyncSession,
        organization_id: UUID,
        days: int,
        now: datetime | None,
        *,
        metric: StatMetric = StatMetric.issues_opened,
        marker: StatMetric = StatMetric.engine_active,
    ) -> _Series:
        series = _Series(days, now)
        series.watched = await self._stats.watched_days(
            session, organization_id=organization_id, metric=metric, marker=marker, **series.range
        )
        return series

    async def trends(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        days: int,
        now: datetime | None = None,
    ) -> TrendsResponse:
        series = await self._series(session, organization_id, days, now)
        rows = await self._stats.totals(
            session,
            organization_id=organization_id,
            metric=StatMetric.issues_opened,
            by=("day", "threat_type"),
            **series.range,
        )
        by_day: dict[date, dict[ThreatType, int]] = defaultdict(dict)
        totals: Counter[ThreatType] = Counter()
        for day, threat, amount in rows:
            by_day[day][ThreatType(threat)] = amount
            totals[ThreatType(threat)] += amount
        return TrendsResponse(
            **series.period(),
            total=totals.total(),
            by_threat_type=dict(totals.most_common()),
            days=[
                TrendDay(
                    day=day,
                    state=DayState.data,
                    issues=sum(by_day[day].values()),
                    by_threat_type=by_day[day],
                )
                if day in series.watched
                else TrendDay(day=day, state=DayState.no_data, issues=None, by_threat_type=None)
                for day in series.days
            ],
        )

    async def topics(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        days: int,
        now: datetime | None = None,
    ) -> TopicsResponse:
        metric = StatMetric.topic_detected
        series = await self._series(
            session, organization_id, days, now, metric=metric, marker=StatMetric.topics_active
        )
        by_day: Counter[tuple[date, str]] = Counter()
        for day, band, amount in await self._stats.totals(
            session,
            organization_id=organization_id,
            metric=metric,
            by=("day", "confidence"),
            **series.range,
        ):
            by_day[day, band] = amount
        by_topic: dict[UUID, Counter[str]] = defaultdict(Counter)
        for topic_id, band, amount in await self._stats.totals(
            session,
            organization_id=organization_id,
            metric=metric,
            by=("topic_id", "confidence"),
            **series.range,
        ):
            by_topic[topic_id][band] = amount
        most = sorted(by_topic, key=lambda item: (-by_topic[item].total(), item))[:MAX_TOPICS]
        names = await self._topic_names(session, organization_id, most)
        return TopicsResponse(
            **series.period(),
            total=by_day.total(),
            days=[
                TopicDay(
                    day=day,
                    state=DayState.data,
                    high=by_day[day, _HIGH],
                    medium=by_day[day, _MEDIUM],
                )
                if day in series.watched
                else TopicDay(day=day, state=DayState.no_data, high=None, medium=None)
                for day in series.days
            ],
            topics=[
                TopicTotal(
                    topic_id=item,
                    name=names.get(item),
                    high=by_topic[item][_HIGH],
                    medium=by_topic[item][_MEDIUM],
                )
                for item in most
            ],
        )

    async def agents(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        days: int,
        now: datetime | None = None,
    ) -> AgentsResponse:
        series = await self._series(session, organization_id, days, now)
        rows = await self._stats.totals(
            session,
            organization_id=organization_id,
            metric=StatMetric.issues_opened,
            by=("source", "agent_id", "policy_id"),
            **series.range,
        )
        policies = await self._policies(
            session, organization_id, {policy_id for _, _, policy_id, _ in rows if policy_id}
        )
        grouped: dict[tuple[str, UUID | None], list[SourcePolicy]] = defaultdict(list)
        for source, agent_id, policy_id, amount in rows:
            name, detector = policies.get(policy_id, (None, None))
            grouped[source, agent_id].append(
                SourcePolicy(policy_id=policy_id, name=name, detector=detector, issues=amount)
            )
        sources = [
            SourceIssues(
                source=IssueSource(source),
                agent_id=agent_id,
                issues=sum(item.issues for item in found),
                policies=sorted(found, key=lambda item: (-item.issues, item.name or "")),
            )
            for (source, agent_id), found in grouped.items()
        ]
        sources.sort(key=lambda item: (-item.issues, item.source))
        return AgentsResponse(
            **series.period(), total=sum(item.issues for item in sources), sources=sources
        )

    async def _topic_names(
        self, session: AsyncSession, organization_id: UUID, topic_ids: list[UUID]
    ) -> dict[UUID, str]:
        rows = await session.execute(
            select(ContentDetector.id, ContentDetector.name).where(
                ContentDetector.organization_id == organization_id,
                ContentDetector.id.in_(topic_ids),
            )
        )
        return {topic_id: name for topic_id, name in rows.all()}

    async def _policies(
        self, session: AsyncSession, organization_id: UUID, policy_ids: set[UUID]
    ) -> dict[UUID | None, tuple[str, DetectorKey]]:
        policy = AiSecurityPolicy
        rows = await session.execute(
            select(policy.id, policy.name, policy.detector).where(
                policy.organization_id == organization_id, policy.id.in_(policy_ids)
            )
        )
        return {
            policy_id: (name, DetectorKey(detector)) for policy_id, name, detector in rows.all()
        }
