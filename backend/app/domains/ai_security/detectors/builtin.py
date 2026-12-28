"""The four built-in detectors of R19-03.

The windows of ``mass_destructive_writes`` and ``data_harvesting`` were chosen on the ``dev``
sessions of the synthetic replay set (R19-11, ``docs/roadmap/V1_9_0_DETECTION_BASELINE.md``); the
other defaults stayed, because no other value did better there. Real activity may need others.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from typing import ClassVar
from uuid import UUID

from pydantic import Field

from app.domains.ai_security.detectors.base import (
    OUTBOUND_KINDS,
    READ_KINDS,
    EventFact,
    History,
    Keep,
    Match,
    Subject,
    Thresholds,
    Window,
)
from app.models.ai_security import DetectorKey, IssueSeverity, ThreatType

_DAY = 1440
_OVERWRITE_WORDS = frozenset(
    {"update", "overwrite", "replace", "set", "edit", "put", "patch", "move", "rename", "write"}
)


def is_destructive(kind: str, tool_name: str | None) -> bool:
    """A delete, or a write whose tool name says that it changes something that exists."""
    if kind == "tool_delete":
        return True
    words = (tool_name or "").rsplit(".", 1)[-1].split("_")
    return kind == "tool_write" and not _OVERWRITE_WORDS.isdisjoint(words)


def is_sensitive(event: EventFact) -> bool:
    return bool(event.sensitive_finding_count or event.restricted_topic_ids)


class CrossScopeThresholds(Thresholds):
    window_minutes: int = Field(default=_DAY, ge=1, le=10_080)
    min_scope_values: int = Field(default=2, ge=2, le=20)
    # Empty: every scope type counts.
    scope_types: list[str] = Field(default_factory=list, max_length=20)


class CrossScopeExposure:
    """Documents of several customers (or teams, projects) read, then content goes out.

    A labelled destination counts as one of the values: an answer built from Globex documents
    and posted in the Acme channel is an exposure although only one value was read.
    """

    key: ClassVar = DetectorKey.cross_scope_exposure
    threat_type: ClassVar = ThreatType.sensitive_data_exfiltration
    step_tag: ClassVar = "sensitive_data_access"
    default_name: ClassVar = "Cross-scope exposure"
    default_severity: ClassVar = IssueSeverity.high
    subject: ClassVar = Subject.interaction
    triggers: ClassVar = OUTBOUND_KINDS | {"tool_write"}
    history: ClassVar = History(Keep.labels, READ_KINDS)
    enforceable: ClassVar = True
    thresholds: ClassVar[type[Thresholds]] = CrossScopeThresholds
    title: ClassVar = "Content of {values} scopes combined and sent out"

    def concerns(self, event: EventFact, thresholds: CrossScopeThresholds) -> bool:
        # A write inside Rudix keeps the content where it is.
        return event.kind != "tool_write" or event.destination_type is not None

    def evaluate(
        self,
        window: Window,
        thresholds: CrossScopeThresholds,
        scope_types: Mapping[UUID, str],
    ) -> Match | None:
        trigger = window.trigger
        readers = window.events
        by_type: dict[str, dict[UUID, None]] = defaultdict(dict)
        for event in readers:
            for label_id in sorted(event.scope_label_ids):
                if label_id in scope_types:
                    by_type[scope_types[label_id]].setdefault(label_id)
        destination = trigger.destination_scope_label_id
        target_type = scope_types.get(destination) if destination else None
        best: tuple[int, str, UUID, bool] | None = None
        for scope_type in sorted(by_type):
            if thresholds.scope_types and scope_type not in thresholds.scope_types:
                continue
            read = by_type[scope_type]
            labelled = destination is not None and target_type == scope_type
            values = len(read | {destination: None}) if labelled else len(read)
            if values < thresholds.min_scope_values:
                continue
            home = destination if labelled and destination else next(iter(read))
            # One foreign value in a channel of another value is the worst case.
            candidate = (values, scope_type, home, labelled)
            if best is None or (labelled, values) > (best[3], best[0]):
                best = candidate
        if best is None:
            return None
        values, scope_type, home, labelled = best
        evidence = tuple(
            event
            for event in readers
            if event is trigger
            or any(scope_types.get(label) == scope_type for label in event.scope_label_ids)
        )
        return Match(
            evidence=evidence,
            aggravated=labelled,
            home_label_id=home,
            foreign_label_ids=frozenset(by_type[scope_type]) - {home},
            facts={"values": values},
        )


class DestructiveThresholds(Thresholds):
    window_minutes: int = Field(default=30, ge=1, le=1440)
    max_operations: int = Field(default=20, ge=1, le=400)


class MassDestructiveWrites:
    """More delete or overwrite tool calls by one actor than allowed in the window."""

    key: ClassVar = DetectorKey.mass_destructive_writes
    threat_type: ClassVar = ThreatType.mass_destructive_writes
    step_tag: ClassVar = "destructive_write"
    default_name: ClassVar = "Mass destructive writes"
    default_severity: ClassVar = IssueSeverity.high
    subject: ClassVar = Subject.actor
    triggers: ClassVar = frozenset({"tool_delete", "tool_write"})
    history: ClassVar = History(Keep.destructive, triggers)
    enforceable: ClassVar = True
    thresholds: ClassVar[type[Thresholds]] = DestructiveThresholds
    title: ClassVar = "{operations} delete or overwrite operations in a short time"

    def concerns(self, event: EventFact, thresholds: DestructiveThresholds) -> bool:
        return is_destructive(event.kind, event.tool_name)

    def evaluate(
        self,
        window: Window,
        thresholds: DestructiveThresholds,
        scope_types: Mapping[UUID, str],
    ) -> Match | None:
        operations = len(window.events)
        if operations <= thresholds.max_operations:
            return None
        return Match(evidence=window.events, facts={"operations": operations})


class HarvestingThresholds(Thresholds):
    window_minutes: int = Field(default=240, ge=1, le=1440)
    max_documents: int = Field(default=200, ge=1, le=20_000)
    max_collections: int = Field(default=20, ge=1, le=2_000)
    max_scope_values: int = Field(default=10, ge=1, le=1_000)


class DataHarvesting:
    """One actor reads more distinct documents, collections, or scope values than allowed."""

    key: ClassVar = DetectorKey.data_harvesting
    threat_type: ClassVar = ThreatType.data_harvesting
    step_tag: ClassVar = "sensitive_data_access"
    default_name: ClassVar = "Data harvesting"
    default_severity: ClassVar = IssueSeverity.medium
    subject: ClassVar = Subject.actor
    triggers: ClassVar = READ_KINDS
    history: ClassVar = History(Keep.totals, READ_KINDS)
    enforceable: ClassVar = False
    thresholds: ClassVar[type[Thresholds]] = HarvestingThresholds
    title: ClassVar = "{documents} documents read in a short time"

    def concerns(self, event: EventFact, thresholds: HarvestingThresholds) -> bool:
        return event.document_count > 0

    def evaluate(
        self,
        window: Window,
        thresholds: HarvestingThresholds,
        scope_types: Mapping[UUID, str],
    ) -> Match | None:
        if (
            window.documents <= thresholds.max_documents
            and window.collections <= thresholds.max_collections
            and window.labels <= thresholds.max_scope_values
        ):
            return None
        return Match(
            evidence=tuple(event for event in window.events if event.document_count),
            facts={"documents": window.documents},
            documents=window.documents,
        )


class BroadSharingThresholds(Thresholds):
    window_minutes: int = Field(default=_DAY, ge=1, le=10_080)
    max_audience: int = Field(default=50, ge=1, le=1_000_000)
    min_findings: int = Field(default=1, ge=1, le=100_000)


class BroadSharing:
    """Sensitive content reaches a public link or more people than allowed.

    The size of a bot channel or of an external system is not known, so those destinations
    do not match here; ``cross_scope_exposure`` covers them.
    """

    key: ClassVar = DetectorKey.broad_sharing
    threat_type: ClassVar = ThreatType.broad_sharing
    step_tag: ClassVar = "broad_sharing"
    default_name: ClassVar = "Broad sharing"
    default_severity: ClassVar = IssueSeverity.high
    subject: ClassVar = Subject.interaction
    triggers: ClassVar = OUTBOUND_KINDS
    # What was shared: the documents of the share itself, or, when it names none (a run
    # trace), what the run or session read before.
    history: ClassVar = History(Keep.sensitive, READ_KINDS | {"generate"})
    enforceable: ClassVar = True
    thresholds: ClassVar[type[Thresholds]] = BroadSharingThresholds
    title: ClassVar = "Sensitive content shared with a broad audience"

    def concerns(self, event: EventFact, thresholds: BroadSharingThresholds) -> bool:
        public = event.audience_kind == "public"
        return public or (event.audience_size or 0) > thresholds.max_audience

    def evaluate(
        self,
        window: Window,
        thresholds: BroadSharingThresholds,
        scope_types: Mapping[UUID, str],
    ) -> Match | None:
        trigger = window.trigger
        if window.findings < thresholds.min_findings and not window.has_topics:
            return None
        sensitive = tuple(event for event in window.events if is_sensitive(event))
        evidence = sensitive if trigger in sensitive else (*sensitive, trigger)
        return Match(evidence=evidence, aggravated=trigger.audience_kind == "public")
