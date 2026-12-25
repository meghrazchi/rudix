"""What the outbound guard needs before it can decide (R19-07): the policies that may stop the
action, and what the content detectors find in the outgoing text, within one deadline."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.detection import ActivePolicy, active_policies, applies
from app.application.ai_security.topic_matching import match_topics
from app.core.config import settings
from app.domains.ai_security.content.engine import (
    Detection,
    DetectorSpec,
    Segment,
    run_text_detectors,
)
from app.domains.ai_security.detectors.content import SensitiveOutputThresholds
from app.domains.ai_security.repositories.content_detectors import (
    BUILTIN_NAME,
    ContentDetectorRepository,
)
from app.domains.ai_security.repositories.policies import PolicyRepository
from app.domains.ai_security.schemas.activity import ActivityEventPayload
from app.domains.ai_security.services.content_detector_service import spec_of
from app.models.ai_content import ConfidenceBand, ContentDetectorKind
from app.models.ai_security import DetectorKey, PolicyAction

SessionFactory = Callable[[], Any]

HOLDING = (PolicyAction.require_approval, PolicyAction.block)
# Policies that look at the restricted topics of the outgoing text.
BY_TOPIC = (DetectorKey.restricted_topic, DetectorKey.broad_sharing)

_policies = PolicyRepository()
_detectors = ContentDetectorRepository()


@dataclass(frozen=True)
class Plan:
    active: list[ActivePolicy]
    held: list[ActivePolicy]
    patterns: list[DetectorSpec]
    topics: list[DetectorSpec]


@dataclass
class Found:
    findings: int = 0
    personal: int = 0
    topics: list[UUID] = field(default_factory=list)
    certain: list[UUID] = field(default_factory=list)
    # Some detector did not finish, so nothing found does not mean that the text is clean.
    patterns_open: bool = False
    topics_open: bool = False


class Deadline:
    def __init__(self) -> None:
        self._end = monotonic() + settings.ai_security_inline_timeout_ms / 1000

    def left(self) -> float:
        left = self._end - monotonic()
        if left <= 0:
            raise TimeoutError
        return left


@asynccontextmanager
async def bounded_reads(session: AsyncSession, deadline: Deadline) -> AsyncIterator[None]:
    """A savepoint whose statements may not outlast the deadline. A cancelled await would close
    the caller's connection; a statement the server stops only undoes the savepoint."""
    limit = "statement_timeout"
    postgresql = session.get_bind().dialect.name == "postgresql"
    async with session.begin_nested():
        before = None
        if postgresql:
            before = await session.scalar(select(func.current_setting(limit)))
            milliseconds = str(max(1, int(deadline.left() * 1000)))
            await session.execute(select(func.set_config(limit, milliseconds, True)))
        deadline.left()
        yield
        if postgresql:
            await session.execute(select(func.set_config(limit, before, True)))


async def load_plan(
    session: AsyncSession, organization_id: UUID, event: ActivityEventPayload
) -> Plan:
    rows = await _policies.list_all(
        session, organization_id=organization_id, limit=settings.ai_security_max_policies
    )
    active = [
        item
        for item in active_policies(rows)
        if event.kind.value in item.detector.triggers and applies(item.policy.applies_to, event)
    ]
    held = [item for item in active if item.policy.action in HOLDING and item.detector.enforceable]
    detectors = await _detectors.list_all(
        session,
        organization_id=organization_id,
        limit=settings.ai_security_max_content_detectors,
    )
    specs = [spec_of(row) for row in detectors if row.enabled]
    if not any(row.kind == ContentDetectorKind.builtin_pii.value for row in detectors):
        # Its row is written when the detectors are first listed; it is on by default.
        specs.append(DetectorSpec(uuid4(), ContentDetectorKind.builtin_pii, BUILTIN_NAME, 1))
    by_topic = any(item.detector.key in BY_TOPIC for item in held)
    return Plan(
        active=active,
        held=held,
        patterns=[spec for spec in specs if spec.kind is not ContentDetectorKind.topic],
        # Topics cost model calls: only when a policy could stop this action for one. Stored
        # activity gets its topics later in any case.
        topics=[spec for spec in specs if by_topic and spec.kind is ContentDetectorKind.topic],
    )


async def search(
    organization_id: UUID,
    plan: Plan,
    texts: Sequence[str],
    user_id: UUID | None,
    deadline: Deadline,
    session_factory: SessionFactory,
) -> Found:
    segments = [Segment(text=text) for text in texts]
    left = deadline.left()
    patterns, topics = await asyncio.wait_for(
        asyncio.gather(
            asyncio.to_thread(run_text_detectors, plan.patterns, segments, valid_cards_only=True),
            match_topics(
                organization_id,
                plan.topics,
                segments,
                user_id=user_id,
                lane="answers",
                budget_seconds=left * 0.9,  # so that it ends by itself and says what is open
                session_factory=session_factory,
            ),
        ),
        left,
    )
    matched = [item for item in topics if item.count and item.confirmed]

    def ids(items: Sequence[Detection]) -> list[UUID]:
        return [item.detector_id for item in items]

    return Found(
        findings=sum(item.count for item in patterns),
        personal=sum(
            item.count for item in patterns if item.kind is ContentDetectorKind.builtin_pii
        ),
        topics=ids(matched),
        certain=ids([item for item in matched if item.band is ConfidenceBand.high]),
        patterns_open=any(item.error for item in patterns),
        topics_open=any(item.error or (item.count and not item.confirmed) for item in topics),
    )


def redacts(plan: Plan) -> bool:
    return any(
        isinstance(item.thresholds, SensitiveOutputThresholds)
        and item.thresholds.redact_personal_data
        for item in plan.active
    )
