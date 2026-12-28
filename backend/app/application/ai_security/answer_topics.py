"""Topics an organization keeps out of answers (R19-05), for the chat and for agents.

An administrator turns a blocked topic of the AI response policy into a ``topic`` detector
with ``blocks_answers``. With ``AI_SECURITY_INLINE_GUARD`` on, the question, the selected
context, and the answer are then compared with it by meaning.

``AnswerTopicGuard`` is made once per question: all its checks share one time budget
(``AI_SECURITY_TOPIC_ANSWER_TIMEOUT_MS``). A text that is about a topic is refused. A text that
could not be checked (no confirmation call left, out of time, a failing model) is refused with
its own message and is never cached; ``AI_SECURITY_TOPIC_UNCHECKED_ACTION=allow`` lets it pass
instead. A text that is clearly about something else is not affected by either.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.gate import inline_guard
from app.application.ai_security.topic_matching import match_topics
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import ANSWER_TOPIC_CHECKS_TOTAL, count
from app.domains.ai_security.content.engine import Detection, DetectorSpec, Segment
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.services.content_detector_service import spec_of
from app.models.ai_content import ConfidenceBand, ContentDetectorKind

UNCHECKED_ANSWER = (
    "This answer could not be checked against your organization's content rules. "
    "Please try again in a few minutes."
)
# The matcher ends by itself when the time is up; this only covers its own database reads.
_GRACE_SECONDS = 1.0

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


@dataclass(frozen=True)
class TopicRefusal:
    """Why a text may not be answered from, by detector id; it carries no text."""

    # False: the text could not be checked.
    matched: bool
    # What the policy result, the audit log, and the message record.
    rules: tuple[str, ...]
    # Topics for the activity event: every match, and those with high confidence.
    topic_ids: tuple[UUID, ...]
    high_confidence_ids: tuple[UUID, ...]


class AnswerTopicGuard:
    """The topic checks of one question."""

    def __init__(
        self, organization_id: UUID, topics: Sequence[DetectorSpec], *, user_id: UUID | None
    ) -> None:
        self._organization_id = organization_id
        self._topics = tuple(topics)
        self._user_id = user_id
        self._seconds_left = settings.ai_security_topic_answer_timeout_ms / 1000
        # A check did not finish: nothing that depends on it may be cached.
        self.unchecked = False
        self.refusal: TopicRefusal | None = None

    async def check(self, texts: Sequence[str], *, stage: str) -> TopicRefusal | None:
        """``stage`` is question, context, or answer. ``None``: the text may be used."""
        started = monotonic()
        try:
            found = await asyncio.wait_for(
                match_topics(
                    self._organization_id,
                    self._topics,
                    [Segment(text=text) for text in texts],
                    user_id=self._user_id,
                    lane="answers",
                    budget_seconds=self._seconds_left,
                ),
                self._seconds_left + _GRACE_SECONDS,
            )
        except TimeoutError:
            found = [
                Detection(topic.id, topic.kind, topic.version, error="timeout")
                for topic in self._topics
            ]
        self._seconds_left = max(0.0, self._seconds_left - (monotonic() - started))
        matched = [item for item in found if item.count and item.confirmed]
        if matched:
            count(ANSWER_TOPIC_CHECKS_TOTAL, stage=stage, outcome="blocked")
            self.refusal = _refusal(matched, matched=True)
            return self.refusal
        open_ones = [item for item in found if item.count or item.error]
        if not open_ones:
            count(ANSWER_TOPIC_CHECKS_TOTAL, stage=stage, outcome="passed")
            return None
        self.unchecked = True
        self._report(open_ones, stage)
        if settings.ai_security_topic_unchecked_action == "allow":
            return None
        self.refusal = _refusal(open_ones, matched=False)
        return self.refusal

    def _report(self, open_ones: Sequence[Detection], stage: str) -> None:
        errors = {item.error for item in open_ones}
        outcome = (
            "timeout" if "timeout" in errors else "failed" if errors != {None} else "unconfirmed"
        )
        count(ANSWER_TOPIC_CHECKS_TOTAL, stage=stage, outcome=outcome)
        _logger.warning(
            "ai_security.answer_topic_check_incomplete",
            organization_id=str(self._organization_id),
            stage=stage,
            outcome=outcome,
            action=settings.ai_security_topic_unchecked_action,
            detector_ids=[str(item.detector_id) for item in open_ones],
        )


def _refusal(found: Sequence[Detection], *, matched: bool) -> TopicRefusal:
    rule = "restricted_topic" if matched else "restricted_topic_unchecked"
    with_match = [item for item in found if item.count]
    return TopicRefusal(
        matched=matched,
        rules=tuple(f"{rule}:{item.detector_id}" for item in found),
        topic_ids=tuple(item.detector_id for item in with_match),
        high_confidence_ids=tuple(
            item.detector_id for item in with_match if item.band is ConfidenceBand.high
        ),
    )


async def load_answer_guard(
    session: AsyncSession, organization_id: UUID, *, user_id: UUID | None
) -> AnswerTopicGuard | None:
    """For an agent answer; ``None`` when the flag is off or no topic blocks answers."""
    if not await inline_guard.enabled(session, organization_id):
        return None
    topics = await load_answer_topics(session, organization_id)
    return AnswerTopicGuard(organization_id, topics, user_id=user_id) if topics else None


def topic_grounding(refusal: TopicRefusal | None) -> dict[str, Any]:
    """What an agent answer says about a refusal: ids for the activity record, no text."""
    if refusal is None:
        return {}
    return {
        "restricted_topic_ids": [str(item) for item in refusal.topic_ids],
        "high_confidence_topic_ids": [str(item) for item in refusal.high_confidence_ids],
        "topic_unchecked": not refusal.matched,
    }
