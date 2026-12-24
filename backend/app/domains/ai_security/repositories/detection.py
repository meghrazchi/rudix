"""Bounded reads of the detection engine (R19-03); all scoped to one organization."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.detectors.base import SUCCEEDED, EventFact
from app.domains.ai_security.schemas.activity import as_uuid
from app.models.ai_activity import AiActivityEvent
from app.models.ai_security import UNRESOLVED_STATUSES, AiSecurityIssue
from app.models.data_scope import DataScopeLabel

_EVENT = AiActivityEvent
_COLUMNS = (
    _EVENT.id,
    _EVENT.sequence,
    _EVENT.occurred_at,
    _EVENT.surface,
    _EVENT.kind,
    _EVENT.outcome,
    _EVENT.actor_user_id,
    _EVENT.agent_run_id,
    _EVENT.chat_session_id,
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
)
_LISTS = frozenset({"document_ids", "collection_ids", "scope_label_ids", "restricted_topic_ids"})
SUBJECT_COLUMNS: dict[str, Any] = {
    "run": _EVENT.agent_run_id,
    "session": _EVENT.chat_session_id,
    "actor": _EVENT.actor_user_id,
}


def _fact(row: Any) -> EventFact:
    values = {name: value for name, value in row._mapping.items() if name != "position"}
    for name in _LISTS:
        values[name] = frozenset(filter(None, map(as_uuid, values[name] or ())))
    return EventFact(**values)


class DetectionRepository:
    async def events_after(
        self, session: AsyncSession, *, organization_id: UUID, sequence: int, limit: int
    ) -> list[EventFact]:
        rows = await session.execute(
            select(*_COLUMNS)
            .where(_EVENT.organization_id == organization_id, _EVENT.sequence > sequence)
            .order_by(_EVENT.sequence)
            .limit(limit)
        )
        return [_fact(row) for row in rows.all()]

    async def subject_history(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        subject: str,
        ids: Collection[UUID],
        kinds: Collection[str],
        since: datetime,
        up_to_sequence: int,
        per_subject: int,
    ) -> list[EventFact]:
        """The newest ``per_subject`` succeeded events of each subject, oldest first."""
        column: ColumnElement[Any] = SUBJECT_COLUMNS[subject]
        position = (
            func.row_number()
            .over(partition_by=column, order_by=_EVENT.sequence.desc())
            .label("position")
        )
        newest = (
            select(*_COLUMNS, position)
            .where(
                _EVENT.organization_id == organization_id,
                column.in_(ids),
                _EVENT.occurred_at >= since,
                _EVENT.sequence <= up_to_sequence,
                _EVENT.outcome == SUCCEEDED,
                _EVENT.kind.in_(kinds),
            )
            .subquery()
        )
        rows = await session.execute(
            select(newest).where(newest.c.position <= per_subject).order_by(newest.c.sequence)
        )
        return [_fact(row) for row in rows.all()]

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
