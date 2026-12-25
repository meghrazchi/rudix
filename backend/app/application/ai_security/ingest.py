"""Moves activity from the outbox into ``ai_activity_events``, in batches (R19-02).

One transaction per batch, under the organization's state row lock: read the oldest rows,
drop events already stored (idempotency key), enrich, insert with consecutive sequence
numbers, delete the outbox rows. Restricted topics are matched before that transaction
(``activity_topics``), so no lock is held during a model call; only rows seen there are stored. A worker killed anywhere leaves the batch untouched, and a
redelivered task finds nothing to do, so every event is stored exactly once.

A payload that does not validate is marked ``failed`` and skipped. When a whole batch fails for
a data reason its rows are retried one by one, so one bad row can never stop an organization.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.activity_topics import Topics, topics_of
from app.application.ai_security.emit import PARKED_FROM, TASK_NAME
from app.application.ai_security.enrich import enrich_events
from app.application.ai_security.failures import is_data_error
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import (
    ACTIVITY_EVENTS_TOTAL,
    ACTIVITY_INGEST_TOTAL,
    TOPIC_ERRORS_TOTAL,
    count,
)
from app.db.session import SessionLocal
from app.domains.ai_security.repositories.activity import ActivityRepository
from app.domains.ai_security.schemas.activity import ActivityBatch, ActivityEventPayload
from app.models.outbox import OutboxMessage

SessionFactory = Callable[[], Any]

_logger = get_logger("events.ai_security")
_repository = ActivityRepository()


class OrganizationBusyError(Exception):
    """Another worker is processing this organization."""


def _parse(rows: Sequence[OutboxMessage]) -> tuple[list[ActivityEventPayload], list[UUID]]:
    """The events of ``rows``, and the rows whose payload is not valid."""
    events: list[ActivityEventPayload] = []
    rejected: list[UUID] = []
    for row in rows:
        try:
            events.extend(ActivityBatch.model_validate(row.kwargs).events)
        except ValidationError:
            rejected.append(row.id)
    return events, rejected


async def _pending(session: AsyncSession, organization_id: UUID, limit: int) -> list[OutboxMessage]:
    return await _repository.pending_rows(
        session,
        organization_id=organization_id,
        task_name=TASK_NAME,
        parked_from=PARKED_FROM,
        limit=limit,
    )


async def _look_ahead(
    session_factory: SessionFactory, organization_id: UUID, limit: int
) -> tuple[set[UUID], dict[UUID, Topics]]:
    async with session_factory() as session, session.begin():
        rows = await _pending(session, organization_id, limit)
        events, _ = _parse(rows)
        seen = {row.id for row in rows}
    try:
        return seen, await topics_of(organization_id, events, session_factory=session_factory)
    except Exception as exc:  # activity without topics is better than no activity
        count(TOPIC_ERRORS_TOTAL)
        _logger.error(
            "ai_security.activity_topics_failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        return seen, {}


async def _store(
    session: AsyncSession,
    organization_id: UUID,
    events: list[ActivityEventPayload],
    topics: dict[UUID, Topics],
) -> list[dict[str, Any]]:
    """The rows for the events that are new, without a sequence yet."""
    known = await _repository.known_keys(
        session,
        organization_id=organization_id,
        keys=[event.idempotency_key for event in events],
    )
    fresh: dict[str, ActivityEventPayload] = {}
    for event in events:
        if event.idempotency_key not in known:
            fresh.setdefault(event.idempotency_key, event)
    count(ACTIVITY_INGEST_TOTAL, len(events) - len(fresh), outcome="duplicate")
    if not fresh:
        return []
    return await enrich_events(
        session, organization_id=organization_id, events=list(fresh.values()), topics=topics
    )


async def _ingest_once(session_factory: SessionFactory, organization_id: UUID, limit: int) -> int:
    seen, topics = await _look_ahead(session_factory, organization_id, limit)
    async with session_factory() as session, session.begin():
        state = await _repository.lock_state(session, organization_id=organization_id)
        if state is None:
            raise OrganizationBusyError
        rows = [row for row in await _pending(session, organization_id, limit) if row.id in seen]
        if not rows:
            return 0
        events, rejected = _parse(rows)
        values = await _store(session, organization_id, events, topics) if events else []
        now = datetime.now(UTC)
        for offset, item in enumerate(values, start=1):
            item.update(id=uuid4(), sequence=state.last_sequence + offset, created_at=now)
        await _repository.insert_events(session, values)
        state.last_sequence += len(values)
        await _repository.reject_rows(session, rejected, error="ValidationError")
        await _repository.delete_rows(session, [row.id for row in rows if row.id not in rejected])
        taken = len(rows)
    for item in values:
        count(ACTIVITY_EVENTS_TOTAL, surface=item["surface"], kind=item["kind"])
    count(ACTIVITY_INGEST_TOTAL, len(values), outcome="stored")
    _report_rejected(organization_id, len(rejected))
    return taken


def _report_rejected(organization_id: UUID, rejected: int) -> None:
    if rejected:
        count(ACTIVITY_INGEST_TOTAL, rejected, outcome="rejected")
        _logger.error(
            "ai_security.activity_rejected",
            organization_id=str(organization_id),
            rejected=rejected,
        )


async def _reject_oldest(session_factory: SessionFactory, organization_id: UUID, error: str) -> int:
    async with session_factory() as session, session.begin():
        rows = await _pending(session, organization_id, 1)
        await _repository.reject_rows(session, [row.id for row in rows], error=error)
    _report_rejected(organization_id, len(rows))
    return len(rows)


async def ingest_batch(
    organization_id: UUID, *, session_factory: SessionFactory = SessionLocal
) -> int:
    """Store up to one batch; return how many outbox rows were taken (0 when none wait)."""
    limit = settings.ai_security_ingest_batch_size
    try:
        return await _ingest_once(session_factory, organization_id, limit)
    except Exception as exc:
        if not is_data_error(exc):
            raise
        _logger.warning(
            "ai_security.ingest_batch_failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
    taken = 0
    for _ in range(limit):
        try:
            step = await _ingest_once(session_factory, organization_id, 1)
        except Exception as exc:
            if not is_data_error(exc):
                raise
            step = await _reject_oldest(session_factory, organization_id, type(exc).__name__)
        if step == 0:
            break
        taken += step
    return taken
