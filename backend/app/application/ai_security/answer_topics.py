"""Topics an organization keeps out of chat answers (R19-05).

An administrator turns a blocked topic of the AI response policy into a ``topic`` detector
with ``blocks_answers``. With ``AI_SECURITY_INLINE_GUARD`` on, the chat then compares the
question, the selected context, and the answer with it by meaning.

One check has ``AI_SECURITY_TOPIC_ANSWER_TIMEOUT_MS``. A check that fails or runs out of time
lets the text pass (D28: only outbound deliveries fail closed); it is counted and logged. A
medium result that the utility model did not confirm lets the text pass too.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.topic_matching import match_topics
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import ANSWER_TOPIC_CHECKS_TOTAL, count
from app.domains.ai_security.content.engine import DetectorSpec, Segment
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.services.content_detector_service import spec_of
from app.models.ai_content import ContentDetectorKind

_logger = get_logger("events.ai_security")
_repository = ContentDetectorRepository()


async def load_answer_topics(
    session: AsyncSession, organization_id: UUID
) -> tuple[DetectorSpec, ...]:
    rows = await _repository.enabled(
        session,
        organization_id=organization_id,
        limit=settings.ai_security_max_content_detectors,
        kind=ContentDetectorKind.topic,
        blocks_answers=True,
    )
    return tuple(spec_of(row) for row in rows)


def topics_revision(topics: Sequence[DetectorSpec]) -> list[object]:
    """Cache key material: what decides whether an answer may be given."""
    return [
        settings.ai_security_topic_high_similarity,
        settings.ai_security_topic_medium_similarity,
        *([str(topic.id), topic.version] for topic in topics),
    ]


async def blocked_topics(
    organization_id: UUID,
    topics: Sequence[DetectorSpec],
    texts: Sequence[str],
    *,
    stage: str,
    user_id: UUID | None,
) -> list[DetectorSpec]:
    """The topics that ``texts`` are about; ``stage`` is question, context, or answer."""
    segments = [Segment(text=text) for text in texts]
    try:
        found = await asyncio.wait_for(
            match_topics(organization_id, topics, segments, user_id=user_id),
            settings.ai_security_topic_answer_timeout_ms / 1000,
        )
    except TimeoutError:
        _report(organization_id, stage, "timeout")
        return []
    blocked = {item.detector_id for item in found if item.count and item.confirmed}
    if blocked:
        count(ANSWER_TOPIC_CHECKS_TOTAL, stage=stage, outcome="blocked")
        return [topic for topic in topics if topic.id in blocked]
    if any(item.error for item in found):
        _report(organization_id, stage, "failed")
    else:
        count(ANSWER_TOPIC_CHECKS_TOTAL, stage=stage, outcome="passed")
    return []


def _report(organization_id: UUID, stage: str, outcome: str) -> None:
    count(ANSWER_TOPIC_CHECKS_TOTAL, stage=stage, outcome=outcome)
    _logger.warning(
        "ai_security.answer_topic_check_incomplete",
        organization_id=str(organization_id),
        stage=stage,
        outcome=outcome,
    )
