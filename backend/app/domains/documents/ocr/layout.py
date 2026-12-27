"""Text lines from recognized words, and their reading order (columns, right-to-left)."""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from app.domains.documents.ocr.page_image import Box
from app.domains.documents.ocr.tesseract_cli import Word

_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")
_LETTER = re.compile(r"[^\W\d_]")
_MIN_COLUMN_LINES = 3
_COLUMN_GAP = 1.4  # line heights


@dataclass(frozen=True)
class Line:
    text: str
    box: Box
    confidence: float
    words: tuple[Word, ...] = ()

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


def union(boxes: Sequence[Box]) -> Box:
    return (
        min(b[0] for b in boxes), min(b[1] for b in boxes),
        max(b[2] for b in boxes), max(b[3] for b in boxes),
    )  # fmt: skip


def is_rtl(text: str) -> bool:
    """Whether most letters belong to a right-to-left script."""
    letters = len(_LETTER.findall(text))
    return letters > 0 and len(_RTL.findall(text)) * 2 > letters


def mean_confidence(words: Sequence[Word]) -> float:
    """Word confidence weighted by length (a stray dot counts less than a word)."""
    total = sum(len(word.text) for word in words)
    return sum(word.confidence * len(word.text) for word in words) / total if total else 0.0


def make_line(words: Sequence[Word]) -> Line:
    """A line of words given in reading order."""
    return Line(
        text=" ".join(word.text for word in words),
        box=union([word.box for word in words]),
        confidence=mean_confidence(words),
        words=tuple(words),
    )


def engine_lines(words: Sequence[Word]) -> list[Line]:
    """Lines as the engine grouped them; words keep the engine's (logical) order.

    A line that runs over a wide gap joins two columns and is divided there.
    """
    if not words:
        return []
    groups: dict[tuple[int, ...], list[Word]] = {}
    for word in words:
        groups.setdefault(word.line, []).append(word)
    gap = _COLUMN_GAP * median(word.box[3] - word.box[1] for word in words)
    lines: list[Line] = []
    for group in groups.values():
        part = [group[0]]
        for previous, word in itertools.pairwise(group):
            distance = max(word.box[0] - previous.box[2], previous.box[0] - word.box[2])
            if distance > gap:
                lines.append(make_line(part))
                part = []
            part.append(word)
        lines.append(make_line(part))
    return lines


def same_row(a: Box, b: Box) -> bool:
    overlap = min(a[3], b[3]) - max(a[1], b[1])
    return overlap > 0.5 * min(a[3] - a[1], b[3] - b[1])


def overlaps(a: Box, b: Box) -> bool:
    """Whether at least half of the smaller box lies in the other one."""
    wide, high = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return wide > 0 and high > 0 and wide * high >= 0.5 * smaller


def printed_upwards(words: Sequence[Word]) -> list[Word]:
    """Stacks of single characters: an axis title printed upwards, read letter by letter."""
    stacks: list[list[Word]] = []
    for word in sorted(words, key=lambda w: w.box[1]):
        if len(word.text) > 2:
            continue
        x0, y0, x1, _y1 = word.box
        for stack in stacks:
            last = stack[-1].box
            size = max(x1 - x0, last[2] - last[0])
            if min(x1, last[2]) > max(x0, last[0]) and y0 - last[3] <= size:
                stack.append(word)
                break
        else:
            stacks.append([word])
    # A column of numbers (a list, a table) also stands in a stack, but it is not a title.
    titles = [s for s in stacks if 2 * sum(w.text.isdigit() for w in s) <= len(s)]
    # Nor are short words at the same place of alike lines ("of", "by"): they have neighbours.
    return [
        word
        for stack in titles
        if len(stack) >= 4 and 2 * sum(_has_neighbour(w, words) for w in stack) <= len(stack)
        for word in stack
    ]


def _has_neighbour(word: Word, words: Sequence[Word]) -> bool:
    """Whether another word stands beside this one, no further than a space away."""
    x0, y0, x1, y1 = word.box
    return any(
        other is not word
        and max(other.box[0] - x1, x0 - other.box[2]) <= y1 - y0
        and same_row(other.box, word.box)
        for other in words
    )


def visual_rows(words: Sequence[Word]) -> list[list[Word]]:
    """Words that stand side by side, top to bottom, each row from left to right."""
    rows: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.box[1] + w.box[3], w.box[0])):
        if rows and same_row(rows[-1][-1].box, word.box):
            rows[-1].append(word)
        else:
            rows.append([word])
    return [sorted(row, key=lambda w: w.box[0]) for row in rows]


def _gutter(lines: Sequence[Line], width: float) -> float | None:
    """The middle of the widest vertical gap no line crosses, with real text on both sides."""
    best: tuple[float, float] | None = None
    ordered = sorted(lines, key=lambda line: line.box[0])
    reach = ordered[0].box[2]
    for index, line in enumerate(ordered[1:], start=1):
        gap = line.box[0] - reach
        enough = min(index, len(ordered) - index) >= _MIN_COLUMN_LINES
        if gap >= width and enough and (best is None or gap > best[0]):
            best = (gap, reach + gap / 2)
        reach = max(reach, line.box[2])
    return best[1] if best else None


def _bands(lines: Sequence[Line]) -> list[list[Line]]:
    bands: list[list[Line]] = []
    for line in sorted(lines, key=lambda item: item.box[1]):
        if bands and line.box[1] < max(other.box[3] for other in bands[-1]):
            bands[-1].append(line)
        else:
            bands.append([line])
    return bands


def _spans(band: Sequence[Line], left: float, right: float) -> bool:
    return any(line.box[2] - line.box[0] > 0.6 * (right - left) for line in band)


def reading_order(lines: Sequence[Line]) -> list[Line]:
    """Top to bottom, column by column; full-width lines separate column groups."""
    if len(lines) < 2:
        return list(lines)
    rtl = is_rtl(" ".join(line.text for line in lines))
    gap = 1.2 * median(line.height for line in lines)
    left, _, right, _ = union([line.box for line in lines])
    groups: list[tuple[bool, list[Line]]] = []
    for band in _bands(lines):
        spans = _spans(band, left, right)
        if groups and groups[-1][0] == spans:
            groups[-1][1].extend(band)
        else:
            groups.append((spans, list(band)))
    result: list[Line] = []
    for _, group in groups:
        result.extend(_columns(group, gap, rtl))
    return result


def _columns(lines: list[Line], gap: float, rtl: bool) -> list[Line]:
    middle = _gutter(lines, gap) if len(lines) >= 2 * _MIN_COLUMN_LINES else None
    if middle is None:
        rows: list[list[Line]] = []
        for line in sorted(lines, key=lambda item: (item.box[1] + item.box[3], item.box[0])):
            if rows and same_row(rows[-1][-1].box, line.box):
                rows[-1].append(line)
            else:
                rows.append([line])
        return [line for row in rows for line in sorted(row, key=lambda i: i.box[0], reverse=rtl)]
    first = [line for line in lines if line.box[2] <= middle]
    second = [line for line in lines if line.box[2] > middle]
    if rtl:
        first, second = second, first
    return _columns(first, gap, rtl) + _columns(second, gap, rtl)


def paragraphs(lines: Sequence[Line]) -> list[list[Line]]:
    """Lines in reading order, split where the distance or the column changes."""
    if not lines:
        return []
    height = median(line.height for line in lines)
    result = [[lines[0]]]
    for previous, line in itertools.pairwise(lines):
        distance = line.box[1] - previous.box[3]
        if same_row(previous.box, line.box) or -height <= distance <= 0.9 * height:
            result[-1].append(line)
        else:
            result.append([line])
    return result
