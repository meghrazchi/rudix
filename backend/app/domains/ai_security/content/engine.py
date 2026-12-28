"""Run the text detectors (built-in patterns, regex, keywords) over a text (R19-05).

The text is a list of segments (pages or chunks). They are joined with a line break, exactly
as the DLP scan joins pages, so the built-in patterns count what they count today; a match is
then located by its offset. A result holds counts and locations. The matched text never leaves
this module; ``redact_pii`` returns only the cleaned text.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter as Hits
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from prometheus_client import Counter

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import (
    DETECTOR_FAILURES_TOTAL,
    DETECTOR_TIMEOUTS_TOTAL,
    count,
)
from app.domains.ai_security.content.keywords import find_keywords
from app.domains.ai_security.content.safe_regex import (
    PatternTimeoutError,
    budget_for,
    find_matches,
)
from app.domains.documents.services.dlp_service import iter_pattern_spans
from app.models.ai_content import ConfidenceBand, ContentDetectorKind

_logger = get_logger("events.ai_security")
_ORDER = {ConfidenceBand.low: 0, ConfidenceBand.medium: 1, ConfidenceBand.high: 2}


@dataclass(frozen=True)
class DetectorSpec:
    """A detector as plain values, safe to hand to a worker thread."""

    id: UUID
    kind: ContentDetectorKind
    name: str
    version: int
    config: dict[str, Any] = field(default_factory=dict)
    blocks_answers: bool = False


@dataclass(frozen=True)
class Segment:
    text: str
    page: int | None = None
    chunk_index: int | None = None


@dataclass(frozen=True)
class Location:
    page: int | None
    chunk_index: int | None
    count: int


@dataclass(frozen=True)
class Detection:
    """What one detector found. ``error`` set: the check did not finish, so ``count`` is a
    lower bound and an empty result does not mean the text is clean."""

    detector_id: UUID
    kind: ContentDetectorKind
    version: int
    count: int = 0
    band: ConfidenceBand = ConfidenceBand.high
    locations: tuple[Location, ...] = ()
    # (category, count), as in ``Document.dlp_scan_result``.
    categories: tuple[tuple[str, int], ...] = ()
    error: str | None = None
    # False: only medium topic results that the utility model did not confirm.
    confirmed: bool = True


def at_least(band: ConfidenceBand, minimum: ConfidenceBand) -> bool:
    return _ORDER[band] >= _ORDER[minimum]


def join_segments(segments: Sequence[Segment]) -> tuple[str, list[int]]:
    """The joined text and the offset at which each segment starts."""
    starts: list[int] = []
    offset = 0
    for segment in segments:
        starts.append(offset)
        offset += len(segment.text) + 1
    return "\n".join(segment.text for segment in segments), starts


def locate(segments: Sequence[Segment], hits: Hits[int], *, limit: int) -> tuple[Location, ...]:
    """Locations of ``hits`` (segment number to count), in text order, bounded."""
    return tuple(
        Location(segments[number].page, segments[number].chunk_index, hits[number])
        for number in sorted(hits)[:limit]
    )


def _spans(
    spec: DetectorSpec, text: str, *, valid_cards_only: bool
) -> tuple[list[tuple[int, int]], tuple[Any, ...]]:
    if spec.kind is ContentDetectorKind.builtin_pii:
        found = list(iter_pattern_spans(text, valid_cards_only=valid_cards_only))
        counts: Hits[str] = Hits(category for category, _, _ in found)
        return [(start, end) for _, start, end in found], tuple(counts.items())
    if spec.kind is ContentDetectorKind.regex:
        spans = find_matches(
            spec.config["pattern"],
            text,
            ignore_case=bool(spec.config.get("ignore_case")),
            budget_ms=budget_for(text),
            max_matches=settings.ai_security_detector_max_matches,
        )
    else:
        spans = find_keywords(
            tuple(spec.config["terms"]), text, within_words=spec.config.get("within_words")
        )[: settings.ai_security_detector_max_matches]
        if len(spans) < int(spec.config.get("min_count", 1)):
            spans = []
    return spans, ((spec.kind.value, len(spans)),) if spans else ()


def _report(spec: DetectorSpec, event: str, counter: Counter, **values: str) -> None:
    """The detector by id: its pattern and the text stay out of the log."""
    count(counter)
    _logger.error(event, detector_id=str(spec.id), detector_version=spec.version, **values)


def run_text_detectors(
    specs: Sequence[DetectorSpec], segments: Sequence[Segment], *, valid_cards_only: bool = False
) -> list[Detection]:
    """One ``Detection`` per spec that is not a topic. CPU work: call it in a thread.

    A detector that fails says so in its own result and never stops the others.
    ``valid_cards_only``: for the outbound guard; scans of documents count what the DLP scan
    counts.
    """
    text, starts = join_segments(segments)
    limit = settings.ai_security_scan_max_chars
    detections: list[Detection] = []
    for spec in specs:
        if spec.kind is ContentDetectorKind.topic:
            continue
        # The built-in patterns have no cap today and are safe on any length.
        capped = spec.kind is not ContentDetectorKind.builtin_pii and len(text) > limit
        error = "text_too_long" if capped else None
        try:
            spans, categories = _spans(
                spec, text[:limit] if capped else text, valid_cards_only=valid_cards_only
            )
        except PatternTimeoutError:
            _report(spec, "ai_security.content_detector_timeout", DETECTOR_TIMEOUTS_TOTAL)
            detections.append(Detection(spec.id, spec.kind, spec.version, error="timeout"))
            continue
        except Exception as exc:  # a stored configuration nobody validated, or a bug
            _report(
                spec,
                "ai_security.content_detector_failed",
                DETECTOR_FAILURES_TOTAL,
                error_type=type(exc).__name__,
            )
            detections.append(Detection(spec.id, spec.kind, spec.version, error="failed"))
            continue
        hits: Hits[int] = Hits(bisect_right(starts, start) - 1 for start, _ in spans)
        detections.append(
            Detection(
                spec.id,
                spec.kind,
                spec.version,
                count=len(spans),
                locations=locate(segments, hits, limit=settings.ai_security_finding_max_locations),
                categories=categories,
                error=error,
            )
        )
    return detections


def redact_pii(text: str) -> tuple[str, int]:
    """``text`` with everything the outbound guard counts as personal data replaced by
    ``[REDACTED]``."""
    found = iter_pattern_spans(text, valid_cards_only=True)
    spans = sorted((start, end) for _, start, end in found)
    parts: list[str] = []
    position = 0
    for start, end in spans:
        if start >= position:
            parts += [text[position:start], "[REDACTED]"]
        position = max(position, end)
    return "".join([*parts, text[position:]]), len(spans)
