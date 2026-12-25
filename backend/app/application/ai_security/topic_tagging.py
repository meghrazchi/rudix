"""Adds restricted topics to stored activity, apart from the detection itself (R19-05).

Matching calls models, which can be slow or down. The engine (``ingest``, ``detection``)
therefore never waits for it: events are stored and evaluated first, and this step follows with
its own cursor (``topics_sequence``), lease, and time budget. A batch is matched outside any
transaction; then, under the organization's state lock, the topics are written, the detectors
that look at topics are run again for the events that got some, and the cursor moves. A killed
or redelivered task repeats at most one batch, whose answers are cached.

A source that cannot be checked holds back only this step: it is tried again until its event is
``AI_SECURITY_TOPIC_TAG_RETRY_MINUTES`` old, and then passed over and counted
(``rudix_ai_security_topic_events_total{outcome="given_up"}``).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.activity_topics import (
    FoundTopics,
    Topics,
    find_topics,
    source_of,
    topic_specs,
)
from app.application.ai_security.detection import active_policies, detect
from app.application.ai_security.ingest import OrganizationBusyError, SessionFactory
from app.application.ai_security.issue_sink import record_detections
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import TOPIC_EVENTS_TOTAL, count, set_untagged
from app.db.session import SessionLocal, maintenance_session
from app.domains.ai_security.detectors.base import EventFact
from app.domains.ai_security.repositories.activity import ActivityRepository
from app.domains.ai_security.repositories.daily_stats import (
    COUNTED_KINDS,
    DailyStatsRepository,
    StatKey,
    topic_key,
    utc_day,
)
from app.domains.ai_security.repositories.detection import DetectionRepository
from app.domains.ai_security.repositories.policies import PolicyRepository
from app.domains.ai_security.repositories.topics import TopicRepository
from app.domains.ai_security.services.policy_service import organization_policies
from app.models.ai_security import DetectorKey
from app.models.ai_security_stats import StatMetric

# The detectors whose result depends on topics.
TOPIC_DETECTORS = frozenset({DetectorKey.restricted_topic, DetectorKey.broad_sharing})

# ``more``: go on at once. ``idle``: nothing to do now. ``stuck``: the first check failed.
Progress = Literal["more", "idle", "stuck"]

_logger = get_logger("events.ai_security")
_NONE: Topics = (frozenset(), frozenset())
_activity = ActivityRepository()
_reads = DetectionRepository()
_policies = PolicyRepository()
_topics = TopicRepository()
_stats = DailyStatsRepository()


async def dispatch_untagged(
    send: Callable[[UUID], Any],
    *,
    now: datetime | None = None,
    session_factory: SessionFactory = maintenance_session,
) -> int:
    """Lease organizations with untagged events and queue one task each (beat)."""
    async with session_factory() as session, session.begin():
        waiting, organizations = await _topics.claim_untagged(
            session,
            now=now or datetime.now(UTC),
            lease_seconds=settings.ai_security_dispatch_lease_seconds
            + settings.ai_security_topic_tag_budget_seconds,
            limit=settings.ai_security_dispatch_max_organizations,
        )
    set_untagged(waiting)
    for organization_id in organizations:
        send(organization_id)
    return len(organizations)


def _due(events: list[EventFact], found: FoundTopics, now: datetime) -> tuple[list[EventFact], int]:
    """The leading events that are done, and how many of them were given up."""
    oldest = now - timedelta(minutes=settings.ai_security_topic_tag_retry_minutes)
    given_up = 0
    for index, event in enumerate(events):
        if source_of(event) not in found.open:
            continue
        at = (
            event.occurred_at if event.occurred_at.tzinfo else event.occurred_at.replace(tzinfo=UTC)
        )
        if at > oldest:
            return events[:index], given_up
        given_up += 1
    return events, given_up


async def _with_topics(
    session: AsyncSession, organization_id: UUID, events: list[EventFact], found: FoundTopics
) -> list[EventFact]:
    """The events with their topics: found now, sent by the answer guard, or, for a shared
    session, stored on what happened in it before (its text is only read in part)."""
    shared = {
        event.chat_session_id
        for event in events
        if event.chat_session_id and source_of(event) == ("session", event.chat_session_id)
    }
    earlier = await _topics.of_sessions(
        session,
        organization_id=organization_id,
        session_ids=shared,
        before_sequence=events[0].sequence,
    )
    known: dict[UUID, tuple[set[UUID], set[UUID]]] = defaultdict(lambda: (set(), set()))
    for session_id, (every, certain) in earlier.items():
        known[session_id] = set(every), set(certain)
    result = []
    for event in events:
        source = source_of(event)
        matched, high = found.topics.get(source, _NONE) if source else _NONE
        all_topics = event.restricted_topic_ids | matched
        all_high = event.high_confidence_topic_ids | high
        if event.chat_session_id is not None:
            in_session = known[event.chat_session_id]
            if source == ("session", event.chat_session_id):
                all_topics, all_high = all_topics | in_session[0], all_high | in_session[1]
            in_session[0].update(all_topics)
            in_session[1].update(all_high)
        result.append(
            replace(event, restricted_topic_ids=all_topics, high_confidence_topic_ids=all_high)
        )
    return result


async def _count(session: AsyncSession, organization_id: UUID, events: list[EventFact]) -> None:
    """Add to the daily counts, in the transaction that moves the cursor past the events."""
    counts: Counter[StatKey] = Counter(
        topic_key(utc_day(event.occurred_at), topic, high=topic in event.high_confidence_topic_ids)
        for event in events
        if event.kind in COUNTED_KINDS
        for topic in event.restricted_topic_ids
    )
    await _stats.add(session, organization_id=organization_id, counts=counts)
    await _stats.mark(
        session,
        organization_ids=[organization_id],
        metric=StatMetric.topics_active,
        days={utc_day(event.occurred_at) for event in events},
    )


async def _apply(
    session: AsyncSession, organization_id: UUID, before: list[EventFact], found: FoundTopics
) -> int:
    after = await _with_topics(session, organization_id, before, found)
    changed = [new for old, new in zip(before, after, strict=True) if new != old]
    await _topics.store(session, organization_id=organization_id, events=changed)
    await _count(session, organization_id, after)
    if not changed:
        return 0
    policies = active_policies(await organization_policies(session, _policies, organization_id))
    detections = await detect(
        session,
        organization_id,
        after,
        [item for item in policies if item.detector.key in TOPIC_DETECTORS],
    )
    # The rest was found, and recorded, by the evaluation.
    await record_detections(
        session,
        organization_id,
        [
            item
            for item in detections
            if any(event.restricted_topic_ids for event in item.match.evidence)
        ],
    )
    return len(changed)


async def tag_batch(
    organization_id: UUID,
    *,
    now: datetime | None = None,
    session_factory: SessionFactory = SessionLocal,
) -> Progress:
    """Work on up to one batch of stored events."""
    async with session_factory() as session:
        state = await _topics.cursor(session, organization_id=organization_id)
        if state is None or state[0] >= state[1]:
            return "idle"
        start, processed = state
        specs = await topic_specs(session, organization_id)
        events = (
            await _reads.events_after(
                session,
                organization_id=organization_id,
                sequence=start,
                limit=settings.ai_security_topic_tag_batch_size,
                up_to=processed,
            )
            if specs
            else []
        )
    sources = {source for event in events if (source := source_of(event)) is not None}
    found = await find_topics(organization_id, specs, sources, session_factory=session_factory)
    done, given_up = _due(events, found, now or datetime.now(UTC))
    # No topic detector, or retention removed the events: nothing is left to do.
    end = done[-1].sequence if done else (start if events else processed)
    async with session_factory() as session, session.begin():
        locked = await _activity.lock_state(session, organization_id=organization_id)
        if locked is None:
            raise OrganizationBusyError
        if locked.topics_sequence != start:
            return "idle"  # another worker was faster
        tagged = await _apply(session, organization_id, done, found) if done else 0
        await _topics.move(session, organization_id=organization_id, sequence=end)
    count(TOPIC_EVENTS_TOTAL, tagged, outcome="tagged")
    count(TOPIC_EVENTS_TOTAL, given_up, outcome="given_up")
    if found.open:
        _logger.warning(
            "ai_security.topic_tagging_incomplete",
            organization_id=str(organization_id),
            open_sources=len(found.open),
            given_up=given_up,
        )
    if len(done) < len(events):
        return "idle" if done else "stuck"
    return "more" if end < processed else "idle"


async def tag_organization(
    organization_id: UUID, *, session_factory: SessionFactory = SessionLocal
) -> bool:
    """One batch per task, so no organization holds a worker for long; True when more is left.

    Without the lease the dispatcher comes back soon. It stays when the first check has to be
    tried again: the next try then waits for it.
    """
    try:
        progress = await tag_batch(organization_id, session_factory=session_factory)
    except OrganizationBusyError:
        progress = "idle"
    if progress == "idle":
        async with session_factory() as session, session.begin():
            await _topics.release(session, organization_id=organization_id)
    return progress == "more"
