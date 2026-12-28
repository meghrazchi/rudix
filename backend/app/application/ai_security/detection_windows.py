"""Builds the window a detector sees for each event of a batch (R19-03).

The history before the batch is read once per policy and group of subjects; the events of the
batch itself are added in memory, in order. For every event the window is therefore counted
back from that event, not from the end of the batch, and only what the detector's ``history``
asks for is read. Distinct values are kept with the time they were last seen, which is enough
to count them exactly for any later start of the window.

Bounds: ``SUBJECTS_PER_QUERY`` subjects per read and the ``*_PER_SUBJECT`` rows below. The
label bound can change a result; it is counted (``rudix_ai_security_window_caps_total``).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.metrics_ai_security import WINDOW_CAPS_TOTAL, count
from app.domains.ai_security.detectors.base import (
    SUCCEEDED,
    Detector,
    EventFact,
    Keep,
    Window,
    in_window,
)
from app.domains.ai_security.detectors.builtin import is_destructive, is_sensitive
from app.domains.ai_security.repositories.windows import (
    Bound,
    Scope,
    WindowRepository,
    carries_documents,
    carries_labels,
    carries_sensitive_content,
    named_tools,
)

SUBJECTS_PER_QUERY = 20
LABELS_PER_SUBJECT = 500
# Above the highest threshold the API accepts (400 operations, 20,000 documents), so these
# bounds never change a result.
OPERATIONS_PER_SUBJECT = 500
VALUES_PER_SUBJECT = 20_001
# Evidence kept for an issue; the numbers of the window are exact without it.
EVIDENCE_PER_SUBJECT = 500

SUBJECT_ATTRIBUTES = {
    "run": "agent_run_id",
    "session": "chat_session_id",
    "actor": "actor_user_id",
}
_VALUES = {
    "documents": "document_ids",
    "collections": "collection_ids",
    "labels": "scope_label_ids",
}

_logger = get_logger("events.ai_security")
_reads = WindowRepository()


@dataclass
class _Past:
    """What is known of one subject before the batch."""

    events: list[EventFact] = field(default_factory=list)
    seen: dict[str, dict[UUID, datetime]] = field(default_factory=dict)
    larger: list[tuple[datetime, int]] = field(default_factory=list)


def _start(trigger: EventFact, minutes: int) -> datetime:
    return trigger.occurred_at - timedelta(minutes=minutes)


class SubjectWindows:
    """Windows of one policy for a group of subjects of one kind."""

    def __init__(
        self,
        *,
        organization_id: UUID,
        detector: Detector[Any],
        window_minutes: int,
        subject: str,
        triggers: dict[UUID, list[EventFact]],
        closed: dict[UUID, int],
        batch: Sequence[EventFact],
        unstored: bool = False,
    ) -> None:
        self._organization_id = organization_id
        self._detector = detector
        self._minutes = window_minutes
        self._subject = subject
        self._triggers = triggers
        self._closed = closed
        # The batch is not in the database yet, so no read finds it (the outbound guard).
        self._unstored = unstored
        self._batch: dict[UUID, list[EventFact]] = defaultdict(list)
        attribute = SUBJECT_ATTRIBUTES[subject]
        for event in batch:
            if event.outcome == SUCCEEDED and event.kind in detector.history.kinds:
                self._batch[getattr(event, attribute)].append(event)
        self._first_sequence = batch[0].sequence
        self._past: dict[UUID, _Past] = defaultdict(_Past)

    def _scope(self, subject_ids: Sequence[UUID], trigger: EventFact | None = None) -> Scope:
        """The history before the batch, or, with ``trigger``, everything before it."""
        return Scope(
            organization_id=self._organization_id,
            subject=self._subject,
            bounds=tuple(
                Bound(
                    subject_id=item,
                    since=_start(trigger, self._minutes)
                    if trigger
                    else min(_start(event, self._minutes) for event in self._triggers[item]),
                    after_sequence=self._closed.get(item, 0),
                )
                for item in subject_ids
            ),
            kinds=self._detector.history.kinds,
            before_sequence=trigger.sequence if trigger else self._first_sequence,
        )

    async def load(self, session: AsyncSession) -> None:
        keep = self._detector.history.keep
        scope = self._scope(list(self._triggers))
        if keep is Keep.labels:
            events, capped = await _reads.newest_per_label(
                session, scope, per_subject=LABELS_PER_SUBJECT
            )
            self._group(events)
            self._report_capped(len(capped))
        elif keep is Keep.destructive:
            names = await _reads.tool_names(session, scope)
            overwriting = [name for name in names if is_destructive("tool_write", name)]
            self._group(
                await _reads.newest(
                    session,
                    scope,
                    per_subject=OPERATIONS_PER_SUBJECT,
                    only=[named_tools(overwriting)],
                )
            )
        elif keep is Keep.totals:
            for name, column in _VALUES.items():
                seen = await _reads.last_seen(
                    session, scope, column, per_subject=VALUES_PER_SUBJECT
                )
                for subject_id, values in seen.items():
                    self._past[subject_id].seen[name] = values
            larger = await _reads.larger_than_listed(
                session, scope, per_subject=EVIDENCE_PER_SUBJECT
            )
            for subject_id, counts in larger.items():
                self._past[subject_id].larger = counts

    def _group(self, events: Sequence[EventFact]) -> None:
        for event in events:
            self._past[getattr(event, SUBJECT_ATTRIBUTES[self._subject])].events.append(event)

    def _report_capped(self, subjects: int) -> None:
        if subjects:
            count(WINDOW_CAPS_TOTAL, subjects, detector=self._detector.key.value)
            _logger.warning(
                "ai_security.window_capped",
                organization_id=str(self._organization_id),
                detector=self._detector.key.value,
                subjects=subjects,
            )

    async def window(self, session: AsyncSession, subject_id: UUID, trigger: EventFact) -> Window:
        keep = self._detector.history.keep
        if keep is Keep.sensitive:
            return await self._sensitive(session, subject_id, trigger)
        after = self._closed.get(subject_id, 0)
        if keep is Keep.totals:
            return self._totals(subject_id, trigger, after)
        events = [*self._past[subject_id].events, *self._batch[subject_id]]
        if keep is Keep.destructive:
            events = [event for event in events if is_destructive(event.kind, event.tool_name)]
        return Window.of(in_window(events, trigger, self._minutes, after))

    def _totals(self, subject_id: UUID, trigger: EventFact, after: int) -> Window:
        past, start = self._past[subject_id], _start(trigger, self._minutes)
        recent = Window.of(in_window(self._batch[subject_id], trigger, self._minutes, after))
        numbers = {}
        for name, attribute in _VALUES.items():
            values = {item for item, at in past.seen.get(name, {}).items() if at >= start}
            values.update(item for event in recent.events for item in getattr(event, attribute))
            numbers[name] = len(values)
        largest = max((size for at, size in past.larger if at >= start), default=0)
        return replace(
            recent,
            documents=max(numbers["documents"], recent.documents, largest),
            collections=numbers["collections"],
            labels=numbers["labels"],
        )

    async def _sensitive(
        self, session: AsyncSession, subject_id: UUID, trigger: EventFact
    ) -> Window:
        """An event that names its documents is judged by them, else by what was read before.

        Read per event: only an outbound event with a broad audience gets here.
        """
        own = Window.of([trigger])
        if trigger.document_count:
            return own
        scope = self._scope([subject_id], trigger)
        findings, has_topics = await _reads.sensitive_totals(session, scope)
        waiting: list[EventFact] = []
        if self._unstored:
            earlier = in_window(
                self._batch[subject_id], trigger, self._minutes, self._closed.get(subject_id, 0)
            )[:-1]
            waiting = [event for event in earlier if is_sensitive(event)]
            findings += sum(event.sensitive_finding_count for event in waiting)
            has_topics = has_topics or any(event.restricted_topic_ids for event in waiting)
        if not findings and not has_topics:
            return own
        events = await _reads.newest(
            session,
            scope,
            per_subject=EVIDENCE_PER_SUBJECT,
            only=[carries_sensitive_content()],
        )
        return replace(
            own,
            events=(*events, *waiting, trigger),
            findings=own.findings + findings,
            has_topics=own.has_topics or has_topics,
        )

    async def with_evidence(
        self, session: AsyncSession, subject_id: UUID, trigger: EventFact, window: Window
    ) -> Window:
        """The same window with more of its events, for the issue of a match."""
        only = {Keep.totals: carries_documents, Keep.labels: carries_labels}.get(
            self._detector.history.keep
        )
        if only is None:
            return window
        found = await _reads.newest(
            session,
            self._scope([subject_id], trigger),
            per_subject=EVIDENCE_PER_SUBJECT,
            only=[only()],
        )
        events = {event.id: event for event in (*window.events, *found)}
        ordered = tuple(sorted(events.values(), key=lambda event: event.sequence))
        return replace(window, events=ordered)
