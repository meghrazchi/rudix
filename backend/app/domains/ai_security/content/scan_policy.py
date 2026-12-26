"""What data scan policies say about one document (R19-06). Pure.

The policies whose scope covers the document add to the installation's ``DLP_*`` settings: the
stricter of both actions wins (``stricter``), so a policy never weakens them. A policy fires when its detectors found at least ``min_findings`` matches with at least
``min_confidence``; the most severe action of the policies that fire wins.

A finding that an administrator accepted does not count until it grows. When a check under a
restricting policy did not finish, nothing is known about the text, so the document is kept
from the assistant until a scan finishes.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.domains.ai_security.content.engine import Detection, DetectorSpec, at_least
from app.domains.documents.services.dlp_service import DlpAction, DlpFinding, DlpScanResult
from app.models.ai_content import ConfidenceBand, ScanAction

_SEVERITY = {action: rank for rank, action in enumerate(ScanAction)}
_DLP_SEVERITY: dict[DlpAction, int] = {"allow": 0, "warn": 1, "quarantine": 2, "reject": 3}


@dataclass(frozen=True)
class PolicySpec:
    id: UUID
    action: ScanAction
    detector_ids: frozenset[UUID]
    min_findings: int
    min_confidence: ConfidenceBand


@dataclass(frozen=True)
class ScanPlan:
    policies: tuple[PolicySpec, ...]
    detectors: tuple[DetectorSpec, ...]

    def fingerprint(self, accepted: Collection[UUID]) -> str:
        """Changes with everything a decision depends on besides the text."""
        parts = [
            f"{item.id}:{item.action}:{item.min_findings}:{item.min_confidence}:"
            + ",".join(sorted(map(str, item.detector_ids)))
            for item in self.policies
        ]
        parts += [f"{item.id}:{item.version}" for item in self.detectors]
        parts += [f"accepted:{item}" for item in accepted]
        return hashlib.sha256("|".join(sorted(parts)).encode()).hexdigest()


@dataclass(frozen=True)
class ScanDecision:
    action: ScanAction = ScanAction.allow
    # The policies that fired, most severe first.
    policy_ids: tuple[UUID, ...] = ()
    incomplete: bool = False

    @property
    def restricts(self) -> bool:
        return self.action is ScanAction.restrict_from_ai

    @property
    def blocks(self) -> bool:
        return self.action in (ScanAction.quarantine, ScanAction.reject)


def decide(
    plan: ScanPlan, detections: Sequence[Detection], accepted: Mapping[UUID, int]
) -> ScanDecision:
    """``accepted``: the match count up to which an accepted finding stays without effect."""
    by_id = {item.detector_id: item for item in detections}
    fired: list[tuple[int, ScanAction, UUID]] = []
    incomplete = False
    for policy in plan.policies:
        own = [by_id[item] for item in policy.detector_ids if item in by_id]
        total = sum(
            item.count
            for item in own
            if at_least(item.band, policy.min_confidence)
            and item.count > accepted.get(item.detector_id, 0)
        )
        unfinished = any(item.error for item in own)
        incomplete = incomplete or unfinished
        if total >= policy.min_findings:
            fired.append((_SEVERITY[policy.action], policy.action, policy.id))
        elif unfinished and _SEVERITY[policy.action] > _SEVERITY[ScanAction.warn]:
            action = ScanAction.restrict_from_ai
            fired.append((_SEVERITY[action], action, policy.id))
    fired.sort(key=lambda item: (-item[0], str(item[2])))
    return ScanDecision(
        action=fired[0][1] if fired else ScanAction.allow,
        policy_ids=tuple(item[2] for item in fired),
        incomplete=incomplete,
    )


def dlp_result(decision: ScanDecision, detections: Sequence[Detection]) -> DlpScanResult:
    """The decision in the shape of ``Document.dlp_scan_result``, which keeps its four actions:
    ``restrict_from_ai`` is recorded as ``warn``."""
    counts: Counter[str] = Counter()
    for item in detections:
        counts.update(dict(item.categories))
    actions: dict[ScanAction, DlpAction] = {
        ScanAction.allow: "allow",
        ScanAction.warn: "warn",
        ScanAction.restrict_from_ai: "warn",
        ScanAction.quarantine: "quarantine",
        ScanAction.reject: "reject",
    }
    return DlpScanResult(
        action=actions[decision.action],
        findings=[DlpFinding(category=name, count=count) for name, count in counts.items()],
        total_findings=sum(counts.values()),
    )


def stricter(policy: DlpScanResult, installation: DlpScanResult | None) -> DlpScanResult:
    """The stricter action of both. The same patterns may have run twice, so of a category
    that both counted the larger count is kept."""
    if installation is None:
        return policy
    counts = {item.category: item.count for item in installation.findings}
    for item in policy.findings:
        counts[item.category] = max(item.count, counts.get(item.category, 0))
    return DlpScanResult(
        action=max(policy.action, installation.action, key=_DLP_SEVERITY.__getitem__),
        findings=[DlpFinding(category=name, count=count) for name, count in counts.items()],
        total_findings=sum(counts.values()),
    )
