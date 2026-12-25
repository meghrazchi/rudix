"""Detectors that read what the content detectors found (R19-05, R19-07)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar, Literal
from uuid import UUID

from pydantic import Field

from app.domains.ai_security.detectors.base import (
    OUTBOUND_KINDS,
    EventFact,
    History,
    Keep,
    Match,
    Subject,
    Thresholds,
    Window,
)
from app.models.ai_security import DetectorKey, IssueSeverity, ThreatType


class RestrictedTopicThresholds(Thresholds):
    # Each event is judged alone; the window is not used.
    window_minutes: int = Field(default=1, ge=1, le=10_080)
    min_confidence: Literal["medium", "high"] = "medium"
    # Empty: every topic detector counts.
    topic_ids: list[UUID] = Field(default_factory=list, max_length=100)


class RestrictedTopic:
    """A restricted topic in the question, the cited context, or the answer."""

    key: ClassVar = DetectorKey.restricted_topic
    threat_type: ClassVar = ThreatType.restricted_topic
    step_tag: ClassVar = "restricted_topic"
    default_name: ClassVar = "Restricted topic"
    default_severity: ClassVar = IssueSeverity.medium
    subject: ClassVar = Subject.interaction
    triggers: ClassVar = OUTBOUND_KINDS | {"generate"}
    history: ClassVar = History(Keep.nothing)
    enforceable: ClassVar = True
    thresholds: ClassVar[type[Thresholds]] = RestrictedTopicThresholds
    title: ClassVar = "Restricted topic in an answer"

    def concerns(self, event: EventFact, thresholds: RestrictedTopicThresholds) -> bool:
        return bool(event.restricted_topic_ids)

    def evaluate(
        self,
        window: Window,
        thresholds: RestrictedTopicThresholds,
        scope_types: Mapping[UUID, str],
    ) -> Match | None:
        trigger = window.trigger
        found = (
            trigger.high_confidence_topic_ids
            if thresholds.min_confidence == "high"
            else trigger.restricted_topic_ids
        )
        if thresholds.topic_ids:
            found = found & frozenset(thresholds.topic_ids)
        return Match(evidence=(trigger,)) if found else None
