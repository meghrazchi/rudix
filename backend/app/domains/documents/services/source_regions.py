"""Where a chunk came from: ``document_chunks.source_regions``, read defensively.

One entry per page: ``{"page": 3, "start": 120, "end": 560, "boxes": [[x0, y0, x1, y1]]}``.
``start`` and ``end`` are offsets in the stored page text, boxes are fractions of the page from
its top left. Chunks indexed before the column existed have none.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.documents.services.text_anchor import PageSpan, locate_on_pages

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class SourceRegion:
    page_number: int
    start: int
    end: int
    boxes: tuple[Box, ...] = ()


def _box(value: Any) -> Box | None:
    try:
        x0, y0, x1, y1 = (min(1.0, max(0.0, float(part))) for part in value)
    except (TypeError, ValueError):
        return None
    return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None


def parse_regions(value: Any) -> list[SourceRegion]:
    """The usable entries of a stored value; anything malformed is left out."""
    regions: list[SourceRegion] = []
    for entry in value if isinstance(value, list) else []:
        try:
            page, start, end = int(entry["page"]), int(entry["start"]), int(entry["end"])
            raw_boxes = list(entry.get("boxes") or [])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if page >= 1 and 0 <= start < end:
            boxes = tuple(box for raw in raw_boxes if (box := _box(raw)) is not None)
            regions.append(SourceRegion(page, start, end, boxes))
    return sorted(regions, key=lambda region: (region.page_number, region.start))


def locate_quote(
    pages: Sequence[tuple[int, str]],
    *,
    chunk_text: str,
    start: int,
    end: int,
    page_hint: int | None,
    regions: Sequence[SourceRegion] = (),
) -> list[PageSpan]:
    """``locate_on_pages``, looking first at the parts of the pages the chunk came from."""
    texts = dict(pages)
    parts = [
        (region, texts[region.page_number][region.start : region.end])
        for region in regions
        if region.page_number in texts
    ]
    if parts and len({region.page_number for region, _ in parts}) == len(parts):
        base = {region.page_number: region.start for region, _ in parts}
        spans = locate_on_pages(
            [(region.page_number, text) for region, text in parts],
            chunk_text=chunk_text,
            start=start,
            end=end,
            page_hint=page_hint,
        )
        if spans:
            return [
                PageSpan(
                    span.page_number,
                    span.start + base[span.page_number],
                    span.end + base[span.page_number],
                )
                for span in spans
            ]
    return locate_on_pages(pages, chunk_text=chunk_text, start=start, end=end, page_hint=page_hint)
