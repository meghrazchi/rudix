"""Turns detections into issues: one unresolved issue per policy and subject (R19-03).

Runs inside the engine's transaction, so an issue, its evidence links, and the cursor move
together. A detection for a subject that already has an unresolved issue updates it.

Each detection has its own savepoint: one that cannot be written is counted and skipped, so it
never stops the organization. An issue outlives its people: when the actor's account is gone,
the issue is written without the reference and keeps the actor's id in ``correlation_key``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.failures import is_transient
from app.application.ai_security.issue_alerts import announce_issue
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import ISSUE_ERRORS_TOTAL, ISSUES_TOTAL, count
from app.domains.ai_security.detectors.base import Detector, EventFact, Match, distinct_documents
from app.domains.ai_security.repositories.daily_stats import (
    DailyStatsRepository,
    StatKey,
    utc_day,
)
from app.domains.ai_security.repositories.issue_writes import IssueWriteRepository
from app.domains.ai_security.services.scope_resolver import resolve_document_labels
from app.models.ai_security import (
    AiSecurityIssue,
    AiSecurityPolicy,
    IssueSeverity,
    IssueSource,
    IssueStatus,
)
from app.models.ai_security_stats import StatMetric

# Document ids kept on an issue; the counts hold the real numbers.
MAX_RESOURCE_IDS = 500
SEVERITY_ORDER = [item.value for item in IssueSeverity]

_logger = get_logger("events.ai_security")
_repository = IssueWriteRepository()
_stats = DailyStatsRepository()


@dataclass(frozen=True)
class Detection:
    policy: AiSecurityPolicy
    detector: Detector[Any]
    key: str
    event: EventFact
    match: Match

    def merged(self, later: Detection) -> Detection:
        """Two matches of one batch for the same issue: all evidence, the later facts."""
        evidence = {event.id: event for event in (*self.match.evidence, *later.match.evidence)}
        ordered = tuple(sorted(evidence.values(), key=lambda event: event.sequence))
        aggravated = self.match.aggravated or later.match.aggravated
        foreign = self.match.foreign_label_ids | later.match.foreign_label_ids
        return replace(
            later,
            match=replace(
                later.match,
                evidence=ordered,
                documents=max(self.match.documents, later.match.documents),
                aggravated=aggravated,
                foreign_label_ids=foreign - {later.match.home_label_id},
            ),
        )

    @property
    def severity(self) -> str:
        level = SEVERITY_ORDER.index(self.policy.severity) + int(self.match.aggravated)
        return SEVERITY_ORDER[min(level, len(SEVERITY_ORDER) - 1)]


def source_of_issue(event: EventFact) -> IssueSource:
    if event.surface == "mcp":
        return IssueSource.mcp
    by_agent = event.agent_run_id is not None or event.kind.startswith("tool_")
    return IssueSource.agent if by_agent else IssueSource.assistant


def _union(stored: list[str], found: Sequence[UUID]) -> list[str]:
    return list(dict.fromkeys([*stored, *(str(item) for item in found)]))


async def _out_of_scope(session: AsyncSession, organization_id: UUID, match: Match) -> list[UUID]:
    """Documents of the evidence that carry another value of the matched scope type only."""
    if not match.foreign_label_ids:
        return []
    documents = sorted({item for event in match.evidence for item in event.document_ids})
    labels = await resolve_document_labels(
        session, organization_id=organization_id, document_ids=documents[:MAX_RESOURCE_IDS]
    )
    return [
        document_id
        for document_id, held in labels.items()
        if match.home_label_id not in held and held & match.foreign_label_ids
    ]


async def _record(
    session: AsyncSession, organization_id: UUID, detection: Detection
) -> AiSecurityIssue | None:
    """Write one detection; return the issue when it is a new one."""
    policy, detector, event = detection.policy, detection.detector, detection.event
    evidence = detection.match.evidence
    issue = await _repository.unresolved(
        session, organization_id=organization_id, policy_id=policy.id, key=detection.key
    )
    opened = issue is None
    if issue is None:
        issue = AiSecurityIssue(
            organization_id=organization_id,
            policy_id=policy.id,
            detector=detector.key.value,
            threat_type=detector.threat_type.value,
            severity=detection.severity,
            severity_is_manual=False,
            status=IssueStatus.open.value,
            correlation_key=detection.key,
            source=source_of_issue(event).value,
            created_at=datetime.now(UTC),
            actor_user_id=await _repository.existing_user(session, event.actor_user_id),
            first_seen_at=evidence[0].occurred_at,
            last_seen_at=event.occurred_at,
            last_event_sequence=0,
            event_count=0,
            resource_count=0,
            out_of_scope_resource_count=0,
            resource_ids=[],
            out_of_scope_resource_ids=[],
        )
        session.add(issue)
    elif not issue.severity_is_manual:
        issue.severity = max(issue.severity, detection.severity, key=SEVERITY_ORDER.index)
    issue.policy_version = policy.version
    issue.title = detector.title.format(**detection.match.facts)
    issue.agent_run_id = event.agent_run_id
    issue.chat_session_id = event.chat_session_id
    resources = _union(issue.resource_ids, sorted({d for e in evidence for d in e.document_ids}))
    issue.resource_count = max(
        issue.resource_count,
        len(resources),
        detection.match.documents,
        distinct_documents(evidence),
    )
    issue.resource_ids = resources[:MAX_RESOURCE_IDS]
    outside = _union(
        issue.out_of_scope_resource_ids,
        await _out_of_scope(session, organization_id, detection.match),
    )
    issue.out_of_scope_resource_count = max(issue.out_of_scope_resource_count, len(outside))
    issue.out_of_scope_resource_ids = outside[:MAX_RESOURCE_IDS]
    await session.flush()
    if opened:
        # Counted by the day it is opened, so the nightly recount finds the same number.
        key = StatKey(
            utc_day(issue.created_at),
            StatMetric.issues_opened,
            source=issue.source,
            policy_id=issue.policy_id,
            threat_type=issue.threat_type,
        )
        await _stats.add(session, organization_id=organization_id, counts={key: 1})

    room = settings.ai_security_issue_max_events - (
        0 if opened else await _repository.link_count(session, issue.id)
    )
    linked = (
        set()
        if opened
        else await _repository.linked(session, issue.id, [item.id for item in evidence])
    )
    # With the links full, an older event cannot be told from one counted before.
    fresh = [
        item
        for item in evidence
        if item.id not in linked and (room > 0 or item.sequence > issue.last_event_sequence)
    ]
    await _repository.link(session, issue, fresh[-room:] if room > 0 else [])
    issue.event_count += len(fresh)
    if event.sequence >= issue.last_event_sequence:  # not when topics came later
        issue.last_seen_at = event.occurred_at
    issue.last_event_sequence = max(issue.last_event_sequence, evidence[-1].sequence)
    count(
        ISSUES_TOTAL,
        detector=detector.key.value,
        severity=issue.severity,
        change="opened" if opened else "updated",
    )
    _logger.info(
        "ai_security.issue_opened" if opened else "ai_security.issue_updated",
        organization_id=str(organization_id),
        issue_id=str(issue.id),
        detector=detector.key.value,
        severity=issue.severity,
        event_count=issue.event_count,
    )
    return issue if opened else None


async def record_detections(
    session: AsyncSession, organization_id: UUID, detections: Sequence[Detection]
) -> None:
    for detection in detections:
        issue = await _alone(
            session, detection, "write", _record(session, organization_id, detection)
        )
        # An issue nobody was told about is still there to be found.
        if issue is not None:
            await _alone(
                session,
                detection,
                "announce",
                announce_issue(session, issue, action=detection.policy.action),
            )


async def _alone[T](
    session: AsyncSession, detection: Detection, step: str, work: Awaitable[T]
) -> T | None:
    """Run one step of one detection in a savepoint; a failure is counted and skipped."""
    try:
        async with session.begin_nested():
            return await work
    except Exception as exc:
        if is_transient(exc):
            raise
        detector = detection.detector.key.value
        count(ISSUE_ERRORS_TOTAL, detector=detector, step=step)
        _logger.error(
            "ai_security.issue_step_failed",
            organization_id=str(detection.policy.organization_id),
            detector=detector,
            step=step,
            event_id=str(detection.event.id),
            error_type=type(exc).__name__,
        )
        return None
