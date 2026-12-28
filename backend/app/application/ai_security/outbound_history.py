"""What an outbound action would add to the activity, before it happens (R19-07).

Activity is stored by a worker a few seconds after the action. The outbound guard cannot wait
for that: a run may read a document and send it on in the same second. It therefore also reads
the activity that still waits in the outbox, including what the caller's own transaction wrote
and has not committed. Both come from one statement, so an event the worker stores in between is
neither missed nor counted twice.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.emit import PARKED_FROM, TASK_NAME
from app.application.ai_security.enrich import enrich_events
from app.domains.ai_security.detectors.base import EventFact
from app.domains.ai_security.schemas.activity import ActivityBatch, ActivityEventPayload, as_uuid
from app.models.ai_activity import AiSecurityEngineState
from app.models.outbox import OutboxMessage

# Outbox rows that are looked at, the newest first. A busy organization has more than this
# waiting only when its worker is far behind (alert RudixAiSecurityDetectionLagging).
MAX_WAITING = 500

_LISTS = (
    "document_ids",
    "collection_ids",
    "scope_label_ids",
    "restricted_topic_ids",
    "high_confidence_topic_ids",
)
_NOT_FACTS = ("organization_id", "idempotency_key", "destination_id")


def _same_subject(event: ActivityEventPayload, trigger: ActivityEventPayload) -> bool:
    return any(
        value is not None and getattr(event, name) == value
        for name in ("agent_run_id", "chat_session_id", "chat_message_id", "actor_user_id")
        if (value := getattr(trigger, name)) is not None
    )


def _fact(row: dict[str, Any], sequence: int) -> EventFact:
    values = {name: value for name, value in row.items() if name not in _NOT_FACTS}
    for name in _LISTS:
        values[name] = frozenset(filter(None, map(as_uuid, values[name])))
    found = values.pop("output_finding_count")
    return EventFact(
        id=uuid4(),
        sequence=sequence,
        output_finding_count=found or 0,
        output_checked=found is not None,
        **values,
    )


async def facts_before_storing(
    session: AsyncSession, organization_id: UUID, trigger: ActivityEventPayload
) -> list[EventFact]:
    """The waiting events of the same run, session, or person, oldest first, then ``trigger``,
    numbered as if they had just been stored."""
    last = (
        select(AiSecurityEngineState.last_sequence)
        .where(AiSecurityEngineState.organization_id == organization_id)
        .scalar_subquery()
    )
    # ``anchor`` gives a row also when nothing waits.
    waiting = (
        select(OutboxMessage.kwargs, OutboxMessage.available_at)
        .where(
            OutboxMessage.organization_id == organization_id,
            OutboxMessage.status == "pending",
            OutboxMessage.available_at >= PARKED_FROM,
            OutboxMessage.task_name == TASK_NAME,
        )
        .order_by(OutboxMessage.available_at.desc())
        .limit(MAX_WAITING)
        .subquery()
    )
    anchor = select(last.label("last")).subquery()
    rows = (
        await session.execute(
            select(anchor.c.last, waiting.c.kwargs)
            .select_from(anchor.outerjoin(waiting, waiting.c.available_at.is_not(None)))
            .order_by(waiting.c.available_at)
        )
    ).all()
    events = [
        event
        for row in rows
        if row.kwargs is not None
        for event in ActivityBatch.model_validate(row.kwargs).events
        if _same_subject(event, trigger)
    ]
    enriched = await enrich_events(
        session, organization_id=organization_id, events=[*events, trigger]
    )
    first = (rows[0].last or 0) + 1
    return [_fact(row, first + place) for place, row in enumerate(enriched)]
