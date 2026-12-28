"""Record activity without ever failing or delaying the user's action (R19-02).

``emit`` adds one outbox row inside the transaction the action already has open, in a
SAVEPOINT: the events exist exactly when the action committed, no second transaction or
broker call happens on the request path, and any failure rolls back only the savepoint, is
counted, and is logged by class name. The rows are parked: ``available_at`` is the moment of
the emit moved ``PARK_YEARS`` ahead, a time the ``outbox.relay`` task never reaches, and
``ingest.py`` takes them in batches instead of one broker message each. The shifted time also
orders the events of one long transaction, for which ``created_at`` (the transaction's start) is
the same.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.ai_security import gate
from app.core.logging import get_logger
from app.core.metrics_ai_security import ACTIVITY_EMIT_FAILURES_TOTAL, count
from app.domains.ai_security.schemas.activity import ActivityBatch, ActivityEventPayload

TASK_NAME = "ai_security.activity.record"
# A multiple of 400 years keeps the calendar, 29 February included.
PARK_YEARS = 4000
PARKED_FROM = datetime(PARK_YEARS, 1, 1, tzinfo=UTC)

EventBuilder = Callable[[], Sequence[ActivityEventPayload]]

_logger = get_logger("events.ai_security")


def parked(moment: datetime) -> datetime:
    return moment.replace(year=moment.year + PARK_YEARS)


def unparked(available_at: datetime) -> datetime:
    aware = available_at if available_at.tzinfo else available_at.replace(tzinfo=UTC)
    return aware.replace(year=aware.year - PARK_YEARS)


def report_failure(source: str, organization_id: UUID | None, exc: BaseException) -> None:
    count(ACTIVITY_EMIT_FAILURES_TOTAL, source=source)
    _logger.warning(
        "ai_security.emit_failed",
        source=source,
        organization_id=str(organization_id),
        error_type=type(exc).__name__,
    )


async def enqueue_events(
    session: AsyncSession, organization_id: UUID, events: Sequence[ActivityEventPayload]
) -> None:
    """One outbox row for the events of one action; the same action twice adds nothing."""
    batch = ActivityBatch(events=list(events))
    await outbox.enqueue(
        session,
        organization_id=organization_id,
        task_name=TASK_NAME,
        kwargs=batch.model_dump(mode="json", exclude_defaults=True),
        dedupe_key=f"{TASK_NAME}:{organization_id}:{batch.events[0].idempotency_key}",
        available_at=parked(datetime.now(UTC)),
    )


async def emit(
    session: AsyncSession,
    *,
    organization_id: UUID,
    source: str,
    build: EventBuilder,
    enabled: bool | None = None,
) -> bool:
    """Add the events of ``build`` to the caller's open transaction when monitoring is on.

    ``build`` runs only then. Returns whether a row was added; never raises for its own
    failures. The caller commits.
    """
    known = gate.remembered(organization_id) if enabled is None else enabled
    if known is False:
        return False
    # The action's own pending writes first: their errors belong to the caller, not to us.
    await session.flush()
    try:
        if known is None and not await gate.monitoring_enabled(session, organization_id):
            return False
        events = build()
        if not events:
            return False
        async with session.begin_nested():
            await enqueue_events(session, organization_id, events)
        return True
    except Exception as exc:
        report_failure(source, organization_id, exc)
        return False
