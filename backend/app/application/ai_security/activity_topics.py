"""Which restricted topics stored activity is about (R19-05): the texts and the matching.

Used by ``topic_tagging``, outside any transaction, because it calls models. The text comes from
PostgreSQL: the question, the answer, and the cited passages of the event's chat message; the
objective, the answer, and the cited passages of an agent run; or the last messages of a
shared session. The result is ids only.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from time import monotonic
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.application.ai_security.gate import data_scan
from app.application.ai_security.topic_matching import SessionFactory, match_topics
from app.core.config import settings
from app.domains.ai_security.content.engine import DetectorSpec, Segment
from app.domains.ai_security.detectors.base import OUTBOUND_KINDS, EventFact
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.services.content_detector_service import spec_of
from app.models.agent import AgentRun
from app.models.ai_content import ConfidenceBand, ContentDetectorKind
from app.models.chat import ChatMessage, ChatRole, ChatSession
from app.models.citation import Citation

# Where the text of an event is: ``message``, ``run``, or ``session``, and its id.
Source = tuple[str, UUID]
# (every matched topic, those with high confidence).
Topics = tuple[frozenset[UUID], frozenset[UUID]]

_PARALLEL_CHECKS = 8
_MAX_CITATION_ROWS = 20_000
_SESSION_ANSWERS = 50
_RUN_CITATIONS = 50
# A check ends by itself when the time is up; this covers its own database reads.
_GRACE_SECONDS = 5.0

_detectors = ContentDetectorRepository()


@dataclass
class FoundTopics:
    topics: dict[Source, Topics] = field(default_factory=dict)
    # Sources whose check failed or ran out of time.
    open: set[Source] = field(default_factory=set)


async def topic_specs(session: AsyncSession, organization_id: UUID) -> tuple[DetectorSpec, ...]:
    """The enabled topic detectors; empty unless ``data_scan_policies_v2`` is on."""
    if not await data_scan.enabled(session, organization_id):
        return ()
    rows = await _detectors.enabled(
        session,
        organization_id=organization_id,
        limit=settings.ai_security_max_content_detectors,
        kind=ContentDetectorKind.topic,
    )
    return tuple(spec_of(row) for row in rows)


def source_of(event: EventFact) -> Source | None:
    if event.chat_message_id is not None:
        return "message", event.chat_message_id
    if event.agent_run_id is not None:
        answers = event.kind == "generate" or event.kind in OUTBOUND_KINDS
        return ("run", event.agent_run_id) if answers else None
    return ("session", event.chat_session_id) if event.chat_session_id is not None else None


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


async def _run_texts(
    session: AsyncSession, organization_id: UUID, run_ids: set[UUID]
) -> dict[UUID, list[str]]:
    rows = await session.execute(
        select(AgentRun.id, AgentRun.objective, AgentRun.outcome_json).where(
            AgentRun.id.in_(run_ids), AgentRun.organization_id == organization_id
        )
    )
    texts: dict[UUID, list[str]] = {}
    for run_id, objective, stored in rows.all():
        outcome = stored if isinstance(stored, dict) else {}
        cited = outcome.get("citations") or []
        snippets = [item.get("snippet") for item in cited[:_RUN_CITATIONS]]
        texts[run_id] = [
            str(text) for text in (objective, outcome.get("answer"), *snippets) if text
        ]
    return texts


async def _texts(
    session: AsyncSession, organization_id: UUID, sources: Iterable[Source]
) -> dict[Source, list[str]]:
    by_kind: dict[str, set[UUID]] = defaultdict(set)
    for kind, identifier in sources:
        by_kind[kind].add(identifier)
    texts: dict[Source, list[str]] = {}
    if by_kind["message"]:
        messages = await _message_texts(session, organization_id, by_kind["message"])
        texts |= {("message", key): parts for key, parts in messages.items()}
    if by_kind["run"]:
        runs = await _run_texts(session, organization_id, by_kind["run"])
        texts |= {("run", key): parts for key, parts in runs.items()}
    for session_id in by_kind["session"]:
        texts["session", session_id] = await _session_texts(session, organization_id, session_id)
    return texts


async def find_topics(
    organization_id: UUID,
    specs: tuple[DetectorSpec, ...],
    sources: set[Source],
    *,
    session_factory: SessionFactory,
) -> FoundTopics:
    """Check every source, several at a time, within ``AI_SECURITY_TOPIC_TAG_BUDGET_SECONDS``."""
    if not sources:
        return FoundTopics()
    async with session_factory() as session:
        texts = await _texts(session, organization_id, sources)
    found = FoundTopics(open=set(texts))
    deadline = monotonic() + settings.ai_security_topic_tag_budget_seconds
    slots = asyncio.Semaphore(_PARALLEL_CHECKS)

    async def check(source: Source, parts: list[str]) -> None:
        async with slots:
            results = await match_topics(
                organization_id,
                specs,
                [Segment(text=part) for part in parts],
                budget_seconds=max(0.0, deadline - monotonic()),
                session_factory=session_factory,
            )
        if any(item.error in ("failed", "timeout") for item in results):
            return
        found.open.discard(source)
        matched = [item for item in results if item.count]
        high = [item.detector_id for item in matched if item.band is ConfidenceBand.high]
        found.topics[source] = frozenset(item.detector_id for item in matched), frozenset(high)

    tasks = [asyncio.create_task(check(source, parts)) for source, parts in texts.items()]
    try:
        if tasks:
            await asyncio.wait(tasks, timeout=deadline - monotonic() + _GRACE_SECONDS)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return found
