"""Evaluates stored activity against the organization's policies (R19-03).

One transaction per batch, under the same per-organization lock as the ingest: read the events
after the cursor, evaluate, write issues, move the cursor. A redelivered task or a killed
worker therefore cannot evaluate an event twice or skip one. Windows are read from
PostgreSQL with bounded, indexed queries (``detection_windows``); no counter lives in Redis,
so losing Redis changes no result.

A policy that fails for some subjects is rolled back to its savepoint, counted, and skipped,
so neither a detector nor a row can stop the other policies or the organization.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.activity_topics import topic_specs
from app.application.ai_security.detection_windows import (
    SUBJECT_ATTRIBUTES,
    SUBJECTS_PER_QUERY,
    SubjectWindows,
)
from app.application.ai_security.failures import is_transient
from app.application.ai_security.ingest import OrganizationBusyError, SessionFactory
from app.application.ai_security.issue_sink import Detection, record_detections
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import DETECTOR_ERRORS_TOTAL, EVALUATED_EVENTS_TOTAL, count
from app.db.session import SessionLocal
from app.domains.ai_security.detectors import registry
from app.domains.ai_security.detectors.base import (
    DENIED,
    SUCCEEDED,
    Detector,
    EventFact,
    Keep,
    Subject,
    Thresholds,
    Window,
)
from app.domains.ai_security.repositories.activity import ActivityRepository
from app.domains.ai_security.repositories.daily_stats import DailyStatsRepository, utc_day
from app.domains.ai_security.repositories.detection import DetectionRepository
from app.domains.ai_security.repositories.policies import PolicyRepository
from app.domains.ai_security.schemas.activity import ActivityEventPayload
from app.domains.ai_security.services.policy_service import organization_policies
from app.models.ai_security import AiSecurityPolicy, PolicyTarget
from app.models.ai_security_stats import StatMetric

_logger = get_logger("events.ai_security")
_activity = ActivityRepository()
_reads = DetectionRepository()
_policies = PolicyRepository()
_stats = DailyStatsRepository()

SubjectRef = tuple[str, UUID]


@dataclass(frozen=True)
class ActivePolicy:
    policy: AiSecurityPolicy
    detector: Detector[Any]
    thresholds: Thresholds


def subject_of(event: EventFact, subject: Subject) -> SubjectRef | None:
    interaction: SubjectRef | None = None
    if event.agent_run_id is not None:
        interaction = ("run", event.agent_run_id)
    elif event.chat_session_id is not None:
        interaction = ("session", event.chat_session_id)
    actor = ("actor", event.actor_user_id) if event.actor_user_id is not None else None
    return (actor or interaction) if subject is Subject.actor else (interaction or actor)


def applies(target: str, event: EventFact | ActivityEventPayload) -> bool:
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


def counts(event: EventFact) -> bool:
    """It happened, or the outbound guard refused it: an attempt is worth an issue too."""
    return event.outcome == SUCCEEDED or (event.outcome == DENIED and event.output_checked)


def active_policies(policies: Iterable[AiSecurityPolicy]) -> list[ActivePolicy]:
    found = []
    for policy in policies:
        detector = registry.get(policy.detector) if policy.enabled else None
        if detector is not None:
            thresholds = registry.parse_thresholds(detector, policy.thresholds)
            found.append(ActivePolicy(policy, detector, thresholds))
    return found


def _key(subject: SubjectRef | None, event: EventFact) -> str:
    return ":".join(map(str, subject)) if subject else f"event:{event.id}"


async def _scope_types(
    session: AsyncSession, organization_id: UUID, windows: Iterable[Window]
) -> dict[UUID, str]:
    labels = {
        label
        for window in windows
        for event in window.events
        for label in (*event.scope_label_ids, event.destination_scope_label_id)
        if label is not None
    }
    return await _reads.scope_types(session, organization_id=organization_id, label_ids=labels)


async def _detect_alone(
    session: AsyncSession, organization_id: UUID, active: ActivePolicy, events: list[EventFact]
) -> list[Detection]:
    """Events without a run, a session, or an actor: each one stands alone."""
    windows = [Window.of([event]) for event in events]
    scope_types = await _scope_types(session, organization_id, windows)
    found = []
    for window in windows:
        match = active.detector.evaluate(window, active.thresholds, scope_types)
        if match is not None:
            event = window.trigger
            found.append(Detection(active.policy, active.detector, _key(None, event), event, match))
    return found


async def _detect_subjects(
    session: AsyncSession,
    organization_id: UUID,
    active: ActivePolicy,
    subject: str,
    triggers: dict[UUID, list[EventFact]],
    batch: list[EventFact],
    *,
    unstored: bool = False,
) -> list[Detection]:
    policy, detector, thresholds = active.policy, active.detector, active.thresholds
    closed = await _reads.closed_sequences(
        session,
        organization_id=organization_id,
        policy_ids=[policy.id],
        keys={f"{subject}:{item}" for item in triggers},
    )
    last_closed = {UUID(key.partition(":")[2]): last for (_, key), last in closed.items()}
    # An event that is evaluated again for its topics may belong to an issue closed by now.
    triggers = {
        item: later
        for item, events in triggers.items()
        if (later := [event for event in events if event.sequence > last_closed.get(item, 0)])
    }
    if not triggers:
        return []
    windows = SubjectWindows(
        organization_id=organization_id,
        detector=detector,
        window_minutes=thresholds.window_minutes,
        subject=subject,
        triggers=triggers,
        closed=last_closed,
        batch=batch,
        unstored=unstored,
    )
    await windows.load(session)
    totals = detector.history.keep is Keep.totals
    found: list[Detection] = []
    for subject_id, events in triggers.items():
        detection: Detection | None = None
        last: Window | None = None
        # Totals carry no events of their own, so the newest match says everything.
        for event in reversed(events) if totals else events:
            window = await windows.window(session, subject_id, event)
            scope_types = await _scope_types(session, organization_id, [window])
            match = detector.evaluate(window, thresholds, scope_types)
            if match is None:
                continue
            current = Detection(policy, detector, _key((subject, subject_id), event), event, match)
            detection = detection.merged(current) if detection else current
            last = window
            if totals:
                break
        if detection is None or last is None:
            continue
        full = await windows.with_evidence(session, subject_id, last.trigger, last)
        scope_types = await _scope_types(session, organization_id, [full])
        match = detector.evaluate(full, thresholds, scope_types)
        found.append(
            detection.merged(replace(detection, match=match)) if match is not None else detection
        )
    return found


def _groups(
    active: ActivePolicy, events: list[EventFact]
) -> Iterable[tuple[str | None, dict[UUID, list[EventFact]], list[EventFact]]]:
    """``(kind of subject, events per subject, events without one)``, in bounded groups."""
    detector = active.detector
    by_kind: dict[str, dict[UUID, list[EventFact]]] = defaultdict(lambda: defaultdict(list))
    alone = []
    for event in events:
        if (
            not counts(event)
            or event.kind not in detector.triggers
            or not applies(active.policy.applies_to, event)
            or not detector.concerns(event, active.thresholds)
        ):
            continue
        subject = subject_of(event, detector.subject)
        if subject is None:
            alone.append(event)
        else:
            by_kind[subject[0]][subject[1]].append(event)
    if alone:
        yield None, {}, alone
    for kind in SUBJECT_ATTRIBUTES:
        subjects = list(by_kind[kind].items())
        for start in range(0, len(subjects), SUBJECTS_PER_QUERY):
            yield kind, dict(subjects[start : start + SUBJECTS_PER_QUERY]), []


async def detect(
    session: AsyncSession,
    organization_id: UUID,
    events: list[EventFact],
    active: list[ActivePolicy],
    *,
    before_storing: EventFact | None = None,
) -> list[Detection]:
    """Evaluate ``events``. ``before_storing`` is for the outbound guard: only that last event
    is judged, the others are its history, none of them is stored yet, and a failure is
    raised instead of skipped, because the guard has to know that nothing was decided."""
    found: list[Detection] = []
    for item in active:
        key = item.detector.key.value
        for subject, triggers, alone in _groups(
            item, [before_storing] if before_storing else events
        ):
            try:
                async with session.begin_nested():
                    found += (
                        await _detect_subjects(
                            session,
                            organization_id,
                            item,
                            subject,
                            triggers,
                            events,
                            unstored=before_storing is not None,
                        )
                        if subject
                        else await _detect_alone(session, organization_id, item, alone)
                    )
            except Exception as exc:
                if before_storing is not None or is_transient(exc):
                    raise
                count(DETECTOR_ERRORS_TOTAL, detector=key)
                _logger.error(
                    "ai_security.detector_failed",
                    organization_id=str(organization_id),
                    detector=key,
                    subjects=len(triggers) + len(alone),
                    last_sequence=events[-1].sequence,
                    error_type=type(exc).__name__,
                )
    return found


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
        # Nothing to add topics to: that step has nothing to do for these events.
        in_step = state.topics_sequence == state.processed_sequence
        follow = in_step and not await topic_specs(session, organization_id)
        if not events:
            # Retention may have removed events nobody evaluated.
            state.processed_sequence = state.last_sequence
            if follow:
                state.topics_sequence = state.last_sequence
            return 0
        active = active_policies(await organization_policies(session, _policies, organization_id))
        detections = await detect(session, organization_id, events, active) if active else []
        await record_detections(session, organization_id, detections)
        await _stats.mark(
            session,
            organization_ids=[organization_id],
            metric=StatMetric.engine_active,
            days=[utc_day(datetime.now(UTC))],
        )
        state.processed_sequence = events[-1].sequence
        if follow:
            state.topics_sequence = state.processed_sequence
    count(EVALUATED_EVENTS_TOTAL, len(events))
    return len(events)
