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


class SensitiveOutputThresholds(Thresholds):
    # Each event is judged alone; the window is not used.
    window_minutes: int = Field(default=1, ge=1, le=10_080)
    min_findings: int = Field(default=1, ge=1, le=100_000)
    # Replace what the built-in patterns find, where the text can still be changed (a bot
    # answer, and a chat answer when those are checked); only the rest then counts.
    redact_personal_data: bool = False


class SensitiveOutput:
    """The outgoing text itself carries findings of a content detector.

    The outbound guard counts them before the text leaves (``outbound_guard``); without its
    flag no text is read and nothing matches.
    """

    key: ClassVar = DetectorKey.sensitive_output
    threat_type: ClassVar = ThreatType.sensitive_data_in_output
    step_tag: ClassVar = "sensitive_data_in_output"
    default_name: ClassVar = "Sensitive data in output"
    default_severity: ClassVar = IssueSeverity.high
    subject: ClassVar = Subject.interaction
    triggers: ClassVar = OUTBOUND_KINDS | {"generate", "tool_write", "tool_delete"}
    history: ClassVar = History(Keep.nothing)
    enforceable: ClassVar = True
    thresholds: ClassVar[type[Thresholds]] = SensitiveOutputThresholds
    title: ClassVar = "Sensitive data in content that leaves Rudix"

    def concerns(self, event: EventFact, thresholds: SensitiveOutputThresholds) -> bool:
        return event.output_finding_count >= thresholds.min_findings

    def evaluate(
        self,
        window: Window,
        thresholds: SensitiveOutputThresholds,
        scope_types: Mapping[UUID, str],
    ) -> Match | None:
        trigger = window.trigger
        if trigger.output_finding_count < thresholds.min_findings:
            return None
        return Match(evidence=(trigger,), aggravated=trigger.audience_kind == "public")
