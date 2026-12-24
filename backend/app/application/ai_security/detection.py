"""Evaluates stored activity against the organization's policies (R19-03).

One transaction per batch, under the same per-organization lock as the ingest: read the events
after the cursor, evaluate, write issues, move the cursor. A redelivered task or a killed
worker therefore cannot evaluate an event twice or skip one. Windows are read from
PostgreSQL with bounded, indexed queries; no counter lives in Redis, so losing Redis changes
no result.

Bounds: ``AI_SECURITY_EVALUATE_BATCH_SIZE`` events per batch, ``SUBJECTS_PER_QUERY`` runs,
sessions, or actors held in memory at a time, ``EVENTS_PER_SUBJECT`` newest events for each.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.ingest import OrganizationBusyError, SessionFactory
from app.application.ai_security.issue_sink import Detection, record_detections
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import DETECTOR_ERRORS_TOTAL, EVALUATED_EVENTS_TOTAL, count
from app.db.session import SessionLocal
from app.domains.ai_security.detectors import registry
from app.domains.ai_security.detectors.base import (
    SUCCEEDED,
    Detector,
    EventFact,
    Match,
    Subject,
    Thresholds,
    in_window,
)
from app.domains.ai_security.repositories.activity import ActivityRepository
from app.domains.ai_security.repositories.detection import DetectionRepository
from app.domains.ai_security.repositories.policies import PolicyRepository
from app.domains.ai_security.services.policy_service import organization_policies
from app.models.ai_security import AiSecurityPolicy, PolicyTarget

SUBJECTS_PER_QUERY = 20
EVENTS_PER_SUBJECT = 500

_logger = get_logger("events.ai_security")
_activity = ActivityRepository()
_reads = DetectionRepository()
_policies = PolicyRepository()

SubjectRef = tuple[str, UUID]


@dataclass(frozen=True)
class ActivePolicy:
    policy: AiSecurityPolicy
    detector: Detector[Any]
    thresholds: Thresholds


@dataclass(frozen=True)
class _Check:
    """One event that one policy has to look at."""

    event: EventFact
    active: ActivePolicy
    subject: SubjectRef | None

    @property
    def key(self) -> str:
        return ":".join(map(str, self.subject)) if self.subject else f"event:{self.event.id}"


def subject_of(event: EventFact, subject: Subject) -> SubjectRef | None:
    interaction: SubjectRef | None = None
    if event.agent_run_id is not None:
        interaction = ("run", event.agent_run_id)
    elif event.chat_session_id is not None:
        interaction = ("session", event.chat_session_id)
    actor = ("actor", event.actor_user_id) if event.actor_user_id is not None else None
    return (actor or interaction) if subject is Subject.actor else (interaction or actor)


def applies(target: str, event: EventFact) -> bool:
    if target == PolicyTarget.all:
        return True
    by_agent = (
        event.agent_run_id is not None or event.surface == "mcp" or event.kind.startswith("tool_")
    )
    # ``listed`` matches nothing while no agent entity exists (the API refuses it).
    return (
        by_agent
        if target == PolicyTarget.agents
        else (target == PolicyTarget.assistant and not by_agent)
    )


def _active(policies: Iterable[AiSecurityPolicy]) -> list[ActivePolicy]:
    found = []
    for policy in policies:
        detector = registry.get(policy.detector) if policy.enabled else None
        if detector is not None:
            thresholds = registry.parse_thresholds(detector, policy.thresholds)
            found.append(ActivePolicy(policy, detector, thresholds))
    return found


def _checks(events: list[EventFact], active: list[ActivePolicy]) -> list[_Check]:
    return [
        _Check(event, item, subject_of(event, item.detector.subject))
        for event in events
        if event.outcome == SUCCEEDED
        for item in active
        if event.kind in item.detector.triggers and applies(item.policy.applies_to, event)
    ]


async def _histories(
    session: AsyncSession, organization_id: UUID, checks: list[_Check]
) -> dict[SubjectRef, list[EventFact]]:
    """The window events of the subjects of ``checks``, one query per kind of subject."""
    grouped: dict[str, list[_Check]] = defaultdict(list)
    for check in checks:
        if check.subject is not None:
            grouped[check.subject[0]].append(check)
    histories: dict[SubjectRef, list[EventFact]] = defaultdict(list)
    for kind, members in grouped.items():
        rows = await _reads.subject_history(
            session,
            organization_id=organization_id,
            subject=kind,
            ids={check.subject[1] for check in members if check.subject},
            kinds=("retrieve", "tool_read", "tool_write", "tool_delete", "send", "share"),
            since=min(
                check.event.occurred_at - timedelta(minutes=check.active.thresholds.window_minutes)
                for check in members
            ),
            up_to_sequence=max(check.event.sequence for check in members),
            per_subject=EVENTS_PER_SUBJECT,
        )
        attribute = {"run": "agent_run_id", "session": "chat_session_id", "actor": "actor_user_id"}
        for row in rows:
            histories[(kind, getattr(row, attribute[kind]))].append(row)
    return histories


def _evaluate(
    organization_id: UUID, check: _Check, window: list[EventFact], scope_types: dict[UUID, str]
) -> Match | None:
    """A failing detector is counted and skipped; it must not stop the organization."""
    detector = check.active.detector
    try:
        return detector.evaluate(window, check.active.thresholds, scope_types)
    except Exception as exc:
        count(DETECTOR_ERRORS_TOTAL, detector=detector.key.value)
        _logger.error(
            "ai_security.detector_failed",
            organization_id=str(organization_id),
            detector=detector.key.value,
            event_id=str(check.event.id),
            error_type=type(exc).__name__,
        )
        return None


def _chunks(checks: list[_Check]) -> Iterable[list[_Check]]:
    """Checks grouped so that at most ``SUBJECTS_PER_QUERY`` subjects are held at a time."""
    by_subject: dict[SubjectRef | None, list[_Check]] = defaultdict(list)
    for check in checks:
        by_subject[check.subject].append(check)
    subjects = list(by_subject)
    for start in range(0, len(subjects), SUBJECTS_PER_QUERY):
        yield [c for s in subjects[start : start + SUBJECTS_PER_QUERY] for c in by_subject[s]]


async def detect(
    session: AsyncSession,
    organization_id: UUID,
    events: list[EventFact],
    active: list[ActivePolicy],
) -> list[Detection]:
    detections: dict[tuple[UUID, str], Detection] = {}
    for checks in _chunks(_checks(events, active)):
        histories = await _histories(session, organization_id, checks)
        closed = await _reads.closed_sequences(
            session,
            organization_id=organization_id,
            policy_ids=list({check.active.policy.id for check in checks}),
            keys={check.key for check in checks},
        )
        labels = {
            label
            for event in [*(c.event for c in checks), *(e for h in histories.values() for e in h)]
            for label in (*event.scope_label_ids, event.destination_scope_label_id)
            if label is not None
        }
        scope_types = await _reads.scope_types(
            session, organization_id=organization_id, label_ids=labels
        )
        for check in checks:
            identity = (check.active.policy.id, check.key)
            window = in_window(
                histories[check.subject] if check.subject else [],
                check.event,
                check.active.thresholds.window_minutes,
                closed.get(identity, 0),
            )
            match = _evaluate(organization_id, check, window, scope_types)
            if match is not None:
                known = detections.get(identity)
                detection = Detection(
                    check.active.policy, check.active.detector, check.key, check.event, match
                )
                detections[identity] = known.merged(detection) if known else detection
    return list(detections.values())


async def evaluate_batch(
    organization_id: UUID, *, session_factory: SessionFactory = SessionLocal
) -> int:
    """Evaluate up to one batch of stored events; return how many (0 when none wait)."""
    async with session_factory() as session, session.begin():
        state = await _activity.lock_state(session, organization_id=organization_id)
        if state is None:
            raise OrganizationBusyError
        events = await _reads.events_after(
            session,
            organization_id=organization_id,
            sequence=state.processed_sequence,
            limit=settings.ai_security_evaluate_batch_size,
        )
        if not events:
            # Retention may have removed events nobody evaluated.
            state.processed_sequence = state.last_sequence
            return 0
        active = _active(await organization_policies(session, _policies, organization_id))
        detections = await detect(session, organization_id, events, active) if active else []
        await record_detections(session, organization_id, detections)
        state.processed_sequence = events[-1].sequence
    count(EVALUATED_EVENTS_TOTAL, len(events))
    return len(events)
