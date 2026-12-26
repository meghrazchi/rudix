"""Bounded reads of the detection engine (R19-03); all scoped to one organization."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.detectors.base import EventFact
from app.domains.ai_security.schemas.activity import as_uuid
from app.models.ai_activity import AiActivityEvent
from app.models.ai_security import UNRESOLVED_STATUSES, AiSecurityIssue
from app.models.data_scope import DataScopeLabel

_EVENT = AiActivityEvent
COLUMNS = (
    _EVENT.id,
    _EVENT.sequence,
    _EVENT.occurred_at,
    _EVENT.surface,
    _EVENT.kind,
    _EVENT.outcome,
    _EVENT.actor_user_id,
    _EVENT.agent_run_id,
    _EVENT.chat_session_id,
    _EVENT.chat_message_id,
    _EVENT.tool_name,
    _EVENT.destination_type,
    _EVENT.destination_scope_label_id,
    _EVENT.audience_kind,
    _EVENT.audience_size,
    _EVENT.document_ids,
    _EVENT.document_count,
    _EVENT.collection_ids,
    _EVENT.scope_label_ids,
    _EVENT.sensitive_finding_count,
    _EVENT.restricted_topic_ids,
    _EVENT.high_confidence_topic_ids,
    _EVENT.output_finding_count,
)
_LISTS = frozenset(
    {
        "document_ids",
        "collection_ids",
        "scope_label_ids",
        "restricted_topic_ids",
        "high_confidence_topic_ids",
    }
)
SUBJECT_COLUMNS: dict[str, Any] = {
    "run": _EVENT.agent_run_id,
    "session": _EVENT.chat_session_id,
    "actor": _EVENT.actor_user_id,
}


def fact(row: Any) -> EventFact:
    values = {name: value for name, value in row._mapping.items() if name != "position"}
    for name in _LISTS:
        values[name] = frozenset(filter(None, map(as_uuid, values[name] or ())))
    values["output_checked"] = values["output_finding_count"] is not None
    values["output_finding_count"] = values["output_finding_count"] or 0
    return EventFact(**values)


class DetectionRepository:
    async def events_after(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        sequence: int,
        limit: int,
        up_to: int | None = None,
    ) -> list[EventFact]:
        """``up_to``: the last sequence that counts, when it is not the newest event."""
        where = [_EVENT.organization_id == organization_id, _EVENT.sequence > sequence]
        if up_to is not None:
            where.append(_EVENT.sequence <= up_to)
        rows = await session.execute(
            select(*COLUMNS).where(*where).order_by(_EVENT.sequence).limit(limit)
        )
        return [fact(row) for row in rows.all()]

    async def scope_types(
        self, session: AsyncSession, *, organization_id: UUID, label_ids: Collection[UUID]
    ) -> dict[UUID, str]:
        if not label_ids:
            return {}
        rows = await session.execute(
            select(DataScopeLabel.id, DataScopeLabel.scope_type).where(
                DataScopeLabel.organization_id == organization_id, DataScopeLabel.id.in_(label_ids)
            )
        )
        return {label_id: scope_type for label_id, scope_type in rows.all()}

    async def closed_sequences(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        policy_ids: Sequence[UUID],
        keys: Collection[str],
    ) -> dict[tuple[UUID, str], int]:
        """``{(policy, key): last event of its newest closed issue}``."""
        issue = AiSecurityIssue
        rows = await session.execute(
            select(issue.policy_id, issue.correlation_key, func.max(issue.last_event_sequence))
            .where(
                issue.organization_id == organization_id,
                issue.policy_id.in_(policy_ids),
                issue.correlation_key.in_(keys),
                issue.status.not_in([status.value for status in UNRESOLVED_STATUSES]),
            )
            .group_by(issue.policy_id, issue.correlation_key)
        )
        return {(policy_id, key): sequence for policy_id, key, sequence in rows.all()}
