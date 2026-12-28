"""The detector contract (R19-03): a pure function over a window of activity events.

A detector gets a ``Window``: the event that is being evaluated, and what the detector's
``history`` keeps of the earlier events of the same subject. Unrelated events are never part
of it, so no amount of other activity can push evidence out. It returns a ``Match`` or
``None``. It does no I/O, so it is tested on plain values. Further detectors (R19-05, R19-07)
implement ``Detector`` and are added with ``registry.register``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import ClassVar, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.ai_security import DetectorKey, IssueSeverity, ThreatType

READ_KINDS = frozenset({"retrieve", "tool_read"})
OUTBOUND_KINDS = frozenset({"send", "share"})
SUCCEEDED = "succeeded"
DENIED = "denied"


class Subject(StrEnum):
    """Whose events make up the window, and what an issue is about."""

    interaction = "interaction"  # one agent run, else one chat session, else the actor
    actor = "actor"  # one user, else the interaction


@dataclass(frozen=True)
class EventFact:
    id: UUID
    sequence: int
    occurred_at: datetime
    surface: str
    kind: str
    outcome: str = SUCCEEDED
    actor_user_id: UUID | None = None
    agent_run_id: UUID | None = None
    chat_session_id: UUID | None = None
    chat_message_id: UUID | None = None
    tool_name: str | None = None
    destination_type: str | None = None
    destination_scope_label_id: UUID | None = None
    audience_kind: str | None = None
    audience_size: int | None = None
    document_ids: frozenset[UUID] = frozenset()
    document_count: int = 0
    collection_ids: frozenset[UUID] = frozenset()
    scope_label_ids: frozenset[UUID] = frozenset()
    sensitive_finding_count: int = 0
    restricted_topic_ids: frozenset[UUID] = frozenset()
    high_confidence_topic_ids: frozenset[UUID] = frozenset()
    # Findings in the outgoing text itself, when the outbound guard checked it (R19-07).
    output_finding_count: int = 0
    # The guard read the outgoing text. With the outcome ``denied`` it refused the action:
    # nothing left Rudix, but the attempt is still judged.
    output_checked: bool = False


class Keep(StrEnum):
    """What of the window reaches the detector (``detection_windows``)."""

    nothing = "nothing"  # the event is judged alone
    labels = "labels"  # for every distinct scope label, the newest event that carries it
    totals = "totals"  # distinct documents, collections, and labels; no events until a match
    destructive = "destructive"  # the newest delete and overwrite tool calls
    sensitive = "sensitive"  # sum of findings, and the newest events that carry any


@dataclass(frozen=True)
class History:
    keep: Keep
    kinds: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Window:
    """``events``: earlier events, oldest first, then the evaluated one.

    The numbers cover the whole window, also the events that ``events`` leaves out.
    """

    events: tuple[EventFact, ...]
    documents: int = 0
    collections: int = 0
    labels: int = 0
    findings: int = 0
    has_topics: bool = False

    @property
    def trigger(self) -> EventFact:
        return self.events[-1]

    @classmethod
    def of(cls, events: Sequence[EventFact]) -> Window:
        """A window whose numbers come from ``events`` alone."""
        return cls(
            events=tuple(events),
            documents=distinct_documents(events),
            collections=len({item for event in events for item in event.collection_ids}),
            labels=len({item for event in events for item in event.scope_label_ids}),
            findings=sum(event.sensitive_finding_count for event in events),
            has_topics=any(event.restricted_topic_ids for event in events),
        )


class Thresholds(BaseModel):
    """Base of every detector's thresholds; an unknown key is an error, not ignored."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    window_minutes: int = Field(ge=1, le=10_080)


@dataclass(frozen=True)
class Match:
    # The events that prove it, oldest first, the evaluated event included.
    evidence: tuple[EventFact, ...]
    # Raise the policy's severity by one level.
    aggravated: bool = False
    # For scope detectors: a document with a foreign label and not the home label is out of
    # scope.
    home_label_id: UUID | None = None
    foreign_label_ids: frozenset[UUID] = frozenset()
    # Fixed words and numbers for the title template.
    facts: Mapping[str, int] = field(default_factory=dict)
    # Distinct documents, when that is more than the evidence lists.
    documents: int = 0


class Detector[T: Thresholds](Protocol):
    key: ClassVar[DetectorKey]
    threat_type: ClassVar[ThreatType]
    # How a step it matched is tagged in the timeline.
    step_tag: ClassVar[str]
    default_name: ClassVar[str]
    default_severity: ClassVar[IssueSeverity]
    subject: ClassVar[Subject]
    # Only events of these kinds are evaluated.
    triggers: ClassVar[frozenset[str]]
    history: ClassVar[History]
    # D24: may a policy of this detector hold up or refuse an action?
    enforceable: ClassVar[bool]
    thresholds: ClassVar[type[Thresholds]]
    # ``str.format`` with ``Match.facts``.
    title: ClassVar[str]

    def concerns(self, event: EventFact, thresholds: T) -> bool:
        """False when no history could make ``event`` a match; it saves reading the history."""
        ...

    def evaluate(
        self, window: Window, thresholds: T, scope_types: Mapping[UUID, str]
    ) -> Match | None:
        """``scope_types``: label id to scope type, for every label in the window."""
        ...


def in_window(
    events: Sequence[EventFact], trigger: EventFact, minutes: int, after_sequence: int
) -> list[EventFact]:
    """The succeeded events before ``trigger`` that count, then ``trigger``."""
    start = trigger.occurred_at - timedelta(minutes=minutes)
    return [
        event
        for event in events
        if after_sequence < event.sequence < trigger.sequence
        and event.occurred_at >= start
        and event.outcome == SUCCEEDED
    ] + [trigger]


def distinct_documents(events: Sequence[EventFact]) -> int:
    """At least this many documents: an event keeps a bounded list and the real count."""
    listed = {item for event in events for item in event.document_ids}
    return max(len(listed), max((event.document_count for event in events), default=0))
