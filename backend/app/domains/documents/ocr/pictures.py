"""Text inside pictures on a page that also has a text layer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import fitz  # type: ignore[import-untyped]

from app.domains.documents.ocr.page_image import Box
from app.domains.documents.ocr.recognizer import Block, PageRecognizer, RecognizedTable

_MIN_SIDE = 36.0  # points; smaller pictures are icons and bullets
_MIN_SHARE = 0.01
_MAX_PICTURES = 12
_MIN_CONFIDENCE = 0.6
_MIN_CHARACTERS = 4
_INVISIBLE = 3  # PDF text render mode
_SEARCHABLE_CHARACTERS = 100


@dataclass(frozen=True)
class PictureText:
    box: Box  # fractions of the displayed page
    parts: list[list[Block]]
    tables: list[RecognizedTable]
    chart: bool
    confidence: float


def picture_areas(page: Any) -> list[tuple[Box, float]]:
    """Displayed areas of the pictures (points) and their resolution, strips joined."""
    areas: list[tuple[fitz.Rect, float]] = []
    smallest = _MIN_SHARE * page.rect.width * page.rect.height
    for info in page.get_image_info():
        rect = fitz.Rect(info["bbox"]) * page.rotation_matrix
        rect.normalize()
        full_width = rect.width
        rect &= page.rect
        if rect.is_empty:
            continue
        pixels = info["height"] if page.rotation in (90, 270) else info["width"]
        dpi = pixels * 72 / max(1.0, full_width)
        # Scanners store one page as many strips.
        for index, (other, other_dpi) in enumerate(areas):
            same_width = abs(other.x0 - rect.x0) < 3 and abs(other.x1 - rect.x1) < 3
            if same_width and rect.y0 <= other.y1 + 3 and rect.y1 >= other.y0 - 3:
                areas[index] = (other | rect, max(dpi, other_dpi))
                break
        else:
            areas.append((rect, dpi))
    large = [
        (tuple(rect), dpi)
        for rect, dpi in areas
        if min(rect.width, rect.height) >= _MIN_SIDE and rect.get_area() >= smallest
    ]
    return large[:_MAX_PICTURES]


def scan_dpi(page: Any) -> float | None:
    """Resolution of a scanned page: that of its largest picture; None without one."""
    areas = [
        (fitz.Rect(box).get_area(), dpi)
        for box, dpi in picture_areas(page)
        if fitz.Rect(box).get_area() > 0.5 * page.rect.get_area()
    ]
    return max(areas)[1] if areas else None


def _is_searchable_scan(page: Any) -> bool:
    """A scan with an invisible text layer has been recognized before."""
    if scan_dpi(page) is None:
        return False
    invisible = sum(len(s["chars"]) for s in page.get_texttrace() if s["type"] == _INVISIBLE)
    return bool(invisible >= _SEARCHABLE_CHARACTERS)


def read_pictures(page: Any, recognizer: PageRecognizer) -> list[PictureText]:
    areas = picture_areas(page)
    if not areas or _is_searchable_scan(page):
        return []
    words = []
    for word in page.get_text("words"):
        rect = fitz.Rect(word[:4]) * page.rotation_matrix
        rect.normalize()
        words.append(tuple(rect))
    found = []
    for box, dpi in areas:
        area = fitz.Rect(box)
        covered = [word for word in words if area.intersects(fitz.Rect(word))]
        result = recognizer.read(page, region=box, hide=covered, scan_dpi=dpi, picture=True)
        parts = [
            part
            for part in result.parts
            if sum(b.confidence for b in part) >= _MIN_CONFIDENCE * len(part)
        ]
        characters = sum(char.isalnum() for part in parts for block in part for char in block.text)
        if characters < _MIN_CHARACTERS or result.confidence < _MIN_CONFIDENCE:
            continue
        width, height = page.rect.width, page.rect.height
        x0, y0, x1, y1 = box
        place = (
            round(x0 / width, 5), round(y0 / height, 5),
            round(x1 / width, 5), round(y1 / height, 5),
        )  # fmt: skip
        found.append(PictureText(place, parts, result.tables, result.chart, result.confidence))
    return found
