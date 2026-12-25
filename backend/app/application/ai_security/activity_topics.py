"""Which restricted topics a batch of activity is about (R19-05).

Runs in the worker before a batch is stored, outside its transaction, because it calls models.
Nothing runs unless the organization has ``data_scan_policies_v2`` on and a topic detector.
The text comes from PostgreSQL: the question, the answer, and the cited passages of the event's
chat message, or the last answers of a shared session. The result is ids only.

A check that fails leaves its events without topics; the failure is counted
(``rudix_ai_security_topic_errors_total``) and never keeps activity from being stored.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.application.ai_security.gate import data_scan
from app.application.ai_security.topic_matching import SessionFactory, match_topics
from app.core.config import settings
from app.domains.ai_security.content.engine import Segment
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.schemas.activity import ActivityEventPayload
from app.domains.ai_security.services.content_detector_service import spec_of
from app.models.ai_content import ConfidenceBand, ContentDetectorKind
from app.models.chat import ChatMessage, ChatRole, ChatSession
from app.models.citation import Citation

# (every matched topic, those with high confidence) of one chat message or shared session.
Topics = tuple[list[str], list[str]]
NO_TOPICS: Topics = ([], [])

_PARALLEL_CHECKS = 8
_MAX_CITATION_ROWS = 20_000
_SESSION_ANSWERS = 50

_detectors = ContentDetectorRepository()


def source_of(event: ActivityEventPayload) -> UUID | None:
    return event.chat_message_id or event.chat_session_id


async def _message_texts(
    session: AsyncSession, organization_id: UUID, message_ids: set[UUID]
) -> dict[UUID, list[str]]:
    texts: dict[UUID, list[str]] = defaultdict(list)
    asked = aliased(ChatMessage)
    question = (
        select(asked.content)
        .where(
            asked.chat_session_id == ChatMessage.chat_session_id,
            asked.role == ChatRole.user.value,
            asked.created_at <= ChatMessage.created_at,
        )
        .order_by(asked.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(ChatMessage.id, ChatMessage.content, question)
        .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
        .where(ChatMessage.id.in_(message_ids), ChatSession.organization_id == organization_id)
    )
    for message_id, content, asked_text in rows.all():
        texts[message_id] += [content, asked_text or ""]
    cited = await session.execute(
        select(Citation.chat_message_id, Citation.text_snippet)
        .where(Citation.chat_message_id.in_(list(texts)))
        .limit(_MAX_CITATION_ROWS)
    )
    for message_id, snippet in cited.all():
        texts[message_id].append(snippet)
    return texts


async def _session_texts(
    session: AsyncSession, organization_id: UUID, session_id: UUID
) -> list[str]:
    rows = await session.execute(
        select(ChatMessage.content)
        .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
        .where(
            ChatMessage.chat_session_id == session_id,
            ChatSession.organization_id == organization_id,
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(_SESSION_ANSWERS)
    )
    return list(rows.scalars().all())


async def topics_of(
    organization_id: UUID,
    events: Sequence[ActivityEventPayload],
    *,
    session_factory: SessionFactory,
) -> dict[UUID, Topics]:
    """Topics by ``source_of(event)``; a source without a match is left out."""
    messages = {event.chat_message_id for event in events if event.chat_message_id}
    shared = {
        event.chat_session_id
        for event in events
        if event.chat_session_id and not event.chat_message_id
    }
    if not messages and not shared:
        return {}
    async with session_factory() as session:
        if not await data_scan.enabled(session, organization_id):
            return {}
        rows = await _detectors.enabled(
            session,
            organization_id=organization_id,
            limit=settings.ai_security_max_content_detectors,
            kind=ContentDetectorKind.topic,
        )
        if not rows:
            return {}
        specs = [spec_of(row) for row in rows]
        texts = await _message_texts(session, organization_id, messages)
        for session_id in shared:
            texts[session_id] = await _session_texts(session, organization_id, session_id)
    slots = asyncio.Semaphore(_PARALLEL_CHECKS)

    async def check(source: UUID, parts: list[str]) -> tuple[UUID, Topics]:
        async with slots:
            found = await match_topics(
                organization_id,
                specs,
                [Segment(text=part) for part in parts],
                session_factory=session_factory,
            )
        matched = [item for item in found if item.count]
        high = [str(item.detector_id) for item in matched if item.band is ConfidenceBand.high]
        return source, ([str(item.detector_id) for item in matched], high)

    results = await asyncio.gather(*(check(source, parts) for source, parts in texts.items()))
    return {source: topics for source, topics in results if topics[0]}
