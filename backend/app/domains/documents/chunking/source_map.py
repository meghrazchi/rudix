"""Where a chunk comes from: page, character range, and boxes of its source blocks.

Every piece of a chunk keeps the character range it was read from. ``source_regions`` turns
them into the value of ``document_chunks.source_regions``: one entry per page with ``start``
and ``end`` in the stored page text and the ``boxes`` of the extracted blocks in that range
(fractions 0..1 of the page, origin top left; empty when extraction gave none).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.documents.chunking.text_repair import repair_characters

# More boxes than this are merged into their outline per page.
MAX_BOXES_PER_PAGE = 40


@dataclass(frozen=True)
class Span:
    """A character range ``[start, end)`` of one page's text."""

    page_number: int
    start: int
    end: int


def _letters(text: str) -> tuple[str, list[int]]:
    """Letters and digits of ``text`` and the position of each in it."""
    if repair_characters(text) == text:
        kept = [(char, position) for position, char in enumerate(text) if char.isalnum()]
        return "".join(char for char, _ in kept), [position for _, position in kept]
    letters: list[str] = []
    positions: list[int] = []
    for position, char in enumerate(text):
        for repaired in repair_characters(char):
            if repaired.isalnum():
                letters.append(repaired)
                positions.append(position)
    return "".join(letters), positions


def split_span(span: Span, source: str, parts: Sequence[str]) -> list[Span]:
    """The ranges of consecutive ``parts`` of a repaired block inside its source range."""
    _found, positions = _letters(source[span.start : span.end])
    spans: list[Span] = []
    cursor = 0
    for part in parts:
        count = sum(char.isalnum() for char in part)
        if not count or cursor >= len(positions):
            spans.append(span)
            continue
        last = min(cursor + count, len(positions)) - 1
        spans.append(
            Span(
                span.page_number,
                span.start + positions[cursor],
                _through_punctuation(source, span.start + positions[last] + 1, span.end),
            )
        )
        cursor += count
    return spans


def _through_punctuation(source: str, end: int, limit: int) -> int:
    while end < limit and not source[end].isspace() and not source[end].isalnum():
        end += 1
    return end


class PageBoxes:
    """The boxes of one page's extracted blocks, located in the page text.

    ``blocks`` are ``{"text", "bbox"}`` in page text order. They are matched by letters and
    digits only, so the cleaning of white space does not matter; an unknown block is skipped.
    """

    def __init__(self, text: str, blocks: Iterable[Mapping[str, Any]]) -> None:
        self._located: list[tuple[int, int, list[float]]] = []
        letters, positions = _letters(text)
        cursor = 0
        for block in blocks:
            box = _valid_box(block.get("bbox"))
            wanted, _ = _letters(str(block.get("text") or ""))
            at = letters.find(wanted, cursor) if wanted and box else -1
            if at < 0 or box is None:
                continue
            cursor = at + len(wanted)
            self._located.append((positions[at], positions[cursor - 1] + 1, box))

    def within(self, start: int, end: int) -> list[list[float]]:
        return [box for left, right, box in self._located if left < end and right > start]


def _valid_box(value: Any) -> list[float] | None:
    if not isinstance(value, list | tuple) or len(value) != 4:
        return None
    try:
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(edge))) for edge in value)
    except (TypeError, ValueError):
        return None
    return [round(edge, 4) for edge in (x0, y0, x1, y1)] if x1 > x0 and y1 > y0 else None


def source_regions(
    spans: Iterable[Span], boxes: Mapping[int, PageBoxes] | None = None
) -> list[dict[str, Any]]:
    by_page: dict[int, list[Span]] = {}
    for span in spans:
        by_page.setdefault(span.page_number, []).append(span)
    regions = []
    for page_number, found in by_page.items():
        page_boxes = (boxes or {}).get(page_number)
        areas: list[list[float]] = []
        for span in found:
            for box in page_boxes.within(span.start, span.end) if page_boxes else ():
                if box not in areas:
                    areas.append(box)
        regions.append(
            {
                "page": page_number,
                "start": min(span.start for span in found),
                "end": max(span.end for span in found),
                "boxes": areas if len(areas) <= MAX_BOXES_PER_PAGE else [_outline(areas)],
            }
        )
    return regions


def _outline(boxes: list[list[float]]) -> list[float]:
    left, top, right, bottom = zip(*boxes, strict=True)
    return [min(left), min(top), max(right), max(bottom)]
