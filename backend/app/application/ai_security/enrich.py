"""Adds what the emitter leaves out: labels, collections, finding counts, audiences (R19-02).

Everything here runs in the worker, in batches: one bounded query per kind of fact for a
whole batch of events, all scoped to the organization. The request path only stores ids it
already holds.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.activity_topics import NO_TOPICS, Topics, source_of
from app.core.config import settings
from app.domains.ai_security.schemas.activity import ActivityEventPayload, as_uuid
from app.domains.ai_security.services.scope_resolver import resolve_document_labels
from app.domains.bots.services.channel_scopes import parse_installation_config
from app.models.ai_activity import ActivityKind, AudienceKind, DestinationType
from app.models.bot import BotInstallation
from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document
from app.models.organization_member import OrganizationMember

_OUTBOUND = frozenset({ActivityKind.send, ActivityKind.share})
# Citation rows read for shared sessions in one batch.
_MAX_CITATION_ROWS = 20_000


@dataclass
class _Facts:
    session_by_message: dict[UUID, UUID] = field(default_factory=dict)
    actor_by_session: dict[UUID, UUID] = field(default_factory=dict)
    documents_by_message: dict[UUID, dict[UUID, None]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    documents_by_session: dict[UUID, dict[UUID, None]] = field(
        default_factory=lambda: defaultdict(dict)
    )
    labels: dict[UUID, frozenset[UUID]] = field(default_factory=dict)
    collections: dict[UUID, set[UUID]] = field(default_factory=lambda: defaultdict(set))
    findings: dict[UUID, int] = field(default_factory=dict)
    channel_labels: dict[str, UUID] = field(default_factory=dict)
    member_count: int | None = None


def _finding_count(result: Any) -> int:
    total = result.get("total_findings") if isinstance(result, dict) else None
    return total if isinstance(total, int) and total > 0 else 0


async def _chat_facts(
    session: AsyncSession, organization_id: UUID, events: Sequence[ActivityEventPayload]
) -> _Facts:
    facts = _Facts()
    outbound = [event for event in events if event.kind in _OUTBOUND]
    messages = {event.chat_message_id for event in outbound if event.chat_message_id}
    if messages:
        rows = await session.execute(
            select(ChatMessage.id, ChatMessage.chat_session_id)
            .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
            .where(ChatMessage.id.in_(messages), ChatSession.organization_id == organization_id)
        )
        facts.session_by_message = {message: owner for message, owner in rows.all()}
        cited = await session.execute(
            select(Citation.chat_message_id, Citation.document_id)
            .where(Citation.chat_message_id.in_(list(facts.session_by_message)))
            .distinct()
            .limit(_MAX_CITATION_ROWS)
        )
        for message_id, document_id in cited.all():
            facts.documents_by_message[message_id][document_id] = None
    # A shared session exposes every answer in it.
    shared = {
        event.chat_session_id
        for event in outbound
        if event.chat_session_id and not event.chat_message_id
    }
    if shared:
        cited = await session.execute(
            select(ChatMessage.chat_session_id, Citation.document_id)
            .join(Citation, Citation.chat_message_id == ChatMessage.id)
            .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
            .where(
                ChatMessage.chat_session_id.in_(shared),
                ChatSession.organization_id == organization_id,
            )
            .distinct()
            .limit(_MAX_CITATION_ROWS)
        )
        for session_id, document_id in cited.all():
            facts.documents_by_session[session_id][document_id] = None
    sessions = shared | set(facts.session_by_message.values())
    if sessions:
        owners = await session.execute(
            select(ChatSession.id, ChatSession.user_id).where(
                ChatSession.id.in_(sessions), ChatSession.organization_id == organization_id
            )
        )
        facts.actor_by_session = {session_id: owner for session_id, owner in owners.all()}
    return facts


async def _document_facts(
    session: AsyncSession, organization_id: UUID, document_ids: set[UUID], facts: _Facts
) -> None:
    ids = sorted(document_ids)
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        scans = await session.execute(
            select(Document.id, Document.dlp_scan_result).where(
                Document.organization_id == organization_id, Document.id.in_(chunk)
            )
        )
        facts.findings.update(
            {document_id: _finding_count(result) for document_id, result in scans.all()}
        )
        members = await session.execute(
            select(CollectionDocument.document_id, CollectionDocument.collection_id)
            .join(Collection, Collection.id == CollectionDocument.collection_id)
            .where(
                CollectionDocument.document_id.in_(chunk),
                Collection.organization_id == organization_id,
            )
        )
        for document_id, collection_id in members.all():
            facts.collections[document_id].add(collection_id)
    facts.labels = await resolve_document_labels(
        session, organization_id=organization_id, document_ids=ids
    )


async def _destination_facts(
    session: AsyncSession,
    organization_id: UUID,
    events: Sequence[ActivityEventPayload],
    facts: _Facts,
) -> None:
    if any(event.audience_kind is AudienceKind.organization for event in events):
        facts.member_count = await session.scalar(
            select(func.count(OrganizationMember.id)).where(
                OrganizationMember.organization_id == organization_id
            )
        )
    installations = {
        installation_id
        for event in events
        if event.destination_type is DestinationType.bot_channel
        and (installation_id := as_uuid((event.destination_id or "").split(":", 1)[0]))
    }
    if not installations:
        return
    rows = await session.execute(
        select(BotInstallation.id, BotInstallation.config_json).where(
            BotInstallation.id.in_(installations),
            BotInstallation.organization_id == organization_id,
        )
    )
    for installation_id, config in rows.all():
        for scope in parse_installation_config(config).channel_scopes:
            if scope.scope_label_id is not None:
                facts.channel_labels[f"{installation_id}:{scope.channel_id}"] = scope.scope_label_id


def _strings(values: Iterable[UUID], *, limit: int | None = None) -> list[str]:
    return [str(value) for value in sorted(values)][:limit]


def _documents_of(event: ActivityEventPayload, facts: _Facts) -> tuple[list[UUID], int]:
    if event.document_count or event.kind not in _OUTBOUND:
        return event.document_ids, event.document_count
    found: dict[UUID, None] = {}
    if event.chat_message_id is not None:
        found = facts.documents_by_message.get(event.chat_message_id, {})
    elif event.chat_session_id is not None:
        found = facts.documents_by_session.get(event.chat_session_id, {})
    ids = list(found)
    return ids[: settings.ai_security_event_max_document_ids], len(ids)


async def enrich_events(
    session: AsyncSession,
    *,
    organization_id: UUID,
    events: Sequence[ActivityEventPayload],
    topics: Mapping[UUID, Topics] | None = None,
) -> list[dict[str, Any]]:
    """Column values for ``events``, in order; the caller adds ``sequence``."""
    facts = await _chat_facts(session, organization_id, events)
    documents = [_documents_of(event, facts) for event in events]
    every = {document_id for ids, _ in documents for document_id in ids}
    if every:
        await _document_facts(session, organization_id, every, facts)
    await _destination_facts(session, organization_id, events, facts)

    limit = settings.ai_security_event_max_document_ids
    rows: list[dict[str, Any]] = []
    for event, (document_ids, total) in zip(events, documents, strict=True):
        chat_session_id = event.chat_session_id
        if chat_session_id is None and event.chat_message_id is not None:
            chat_session_id = facts.session_by_message.get(event.chat_message_id)
        actor = event.actor_user_id
        if actor is None and chat_session_id is not None:
            actor = facts.actor_by_session.get(chat_session_id)
        audience_size = event.audience_size
        if audience_size is None and event.audience_kind is AudienceKind.organization:
            audience_size = facts.member_count
        labels: set[UUID] = set().union(*(facts.labels.get(i, frozenset()) for i in document_ids))
        collections: set[UUID] = set().union(
            *(facts.collections.get(i, set()) for i in document_ids)
        )
        source = source_of(event)
        matched, high = (topics or {}).get(source, NO_TOPICS) if source else NO_TOPICS
        rows.append(
            {
                "organization_id": organization_id,
                "occurred_at": event.occurred_at,
                "idempotency_key": event.idempotency_key,
                "surface": event.surface.value,
                "kind": event.kind.value,
                "outcome": event.outcome.value,
                "actor_user_id": actor,
                "agent_run_id": event.agent_run_id,
                "chat_session_id": chat_session_id,
                "chat_message_id": event.chat_message_id,
                "tool_name": event.tool_name,
                "destination_type": event.destination_type and event.destination_type.value,
                "destination_id": event.destination_id,
                "destination_scope_label_id": facts.channel_labels.get(event.destination_id or ""),
                "audience_kind": event.audience_kind and event.audience_kind.value,
                "audience_size": audience_size,
                "document_ids": [str(item) for item in document_ids],
                "document_count": total,
                "collection_ids": _strings(collections, limit=limit),
                "scope_label_ids": _strings(labels, limit=limit),
                "sensitive_finding_count": sum(facts.findings.get(i, 0) for i in document_ids),
                "restricted_topic_ids": matched,
                "high_confidence_topic_ids": high,
            }
        )
    return rows
