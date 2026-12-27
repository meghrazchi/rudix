"""Find the printed text of a chart: axis numbers, labels, legend, title, and caption.

Only text that is printed is reported. Values that would have to be measured from bars or
curves are never estimated.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from app.domains.documents.ocr.layout import Line, union
from app.domains.documents.ocr.page_image import Box

_CAPTION = re.compile(
    r"\s*(?:figure|fig|chart|graph|diagram|abbildung|abb|diagramm|schaubild|figura|gráfico|"
    r"graphique|graphe|شکل|نمودار|الشكل|شكل|رسم)\b[\s.:]*[\d۰-۹٠-٩]*",
    re.IGNORECASE,
)
_TICK = re.compile(r"[-\u2212+]?[€$£]?\d{1,3}(?:[ ,.']?\d{3})*(?:[.,]\d+)?\s?[%kKM€$£]?")
_MIN_TICKS = 3
_LABEL_WORDS = 7


@dataclass(frozen=True)
class Chart:
    lines: tuple[int, ...]  # indexes of the lines that belong to the chart
    box: Box
    caption: str | None


def _value(text: str) -> float | None:
    if not _TICK.fullmatch(text.strip()):
        return None
    digits = re.sub(r"[^\d.,-]", "", text.replace("\u2212", "-"))
    digits = re.sub(r"[.,](?=\d{3}(?:\D|$))", "", digits).replace(",", ".")
    try:
        return float(digits)
    except ValueError:
        return None


def _tick_items(lines: Sequence[Line]) -> list[tuple[int, Box, float]]:
    """Numbers that may be axis ticks: whole lines and the first word of a line."""
    items = []
    for index, line in enumerate(lines):
        first = line.words[0] if line.words else None
        text, box = (first.text, first.box) if first is not None else (line.text, line.box)
        value = _value(text)
        if value is not None:
            items.append((index, box, value))
    return items


def _axis(items: list[tuple[int, Box, float]]) -> list[tuple[int, Box, float]]:
    """The longest column of numbers that falls evenly from top to bottom."""
    best: list[tuple[int, Box, float]] = []
    items = sorted(items, key=lambda item: item[1][1])
    for start, first in enumerate(items):
        column = [first] + [
            item
            for item in items[start + 1 :]
            if min(item[1][2], first[1][2]) > max(item[1][0], first[1][0])
        ]
        for second in column[1:]:
            step, drop = second[1][3] - first[1][3], first[2] - second[2]
            if drop <= 0 or step <= 0:
                continue
            chain = [first]
            for item in column[1:]:
                rows = (item[1][3] - first[1][3]) / step
                values = (first[2] - item[2]) / drop
                if round(rows) == len(chain) and abs(rows - values) < 0.08:
                    chain.append(item)
            if len(chain) > len(best):
                best = chain
    return best if len(best) >= _MIN_TICKS else []


def is_caption(text: str) -> bool:
    return bool(_CAPTION.match(text))


def find_chart(lines: Sequence[Line]) -> Chart | None:
    """The chart with the clearest value axis; None when no axis is printed."""
    axis = _axis(_tick_items(lines))
    if not axis:
        return None
    height = median(line.height for line in lines)
    x0, y0, x1, y1 = union([box for _, box, _ in axis])
    if y1 - y0 < 5 * height:
        return None  # numbers on consecutive text lines, for example a list
    members = {index for index, _, _ in axis}
    for index, line in enumerate(lines):
        centre = (line.box[1] + line.box[3]) / 2
        if y0 - height <= centre <= y1 + height and _is_label(line):
            members.add(index)
    caption: int | None = None
    grown = True
    while grown and caption is None:
        grown = False
        x0, y0, x1, y1 = union([lines[index].box for index in members])
        for index, line in enumerate(lines):
            if index in members or line.box[2] < x0 or line.box[0] > x1:
                continue
            distance = max(line.box[1] - y1, y0 - line.box[3])
            if is_caption(line.text) and distance <= 4 * height:
                caption = index
                members.add(index)
                break
            # Titles and legends stand further off than axis labels.
            near = 4 if line.box[1] < y0 else 2
            if distance <= near * height and _is_label(line):
                members.add(index)
                grown = True
                break
    return Chart(
        lines=tuple(sorted(members)),
        box=union([lines[index].box for index in members]),
        caption=lines[caption].text if caption is not None else None,
    )


def _is_label(line: Line) -> bool:
    text = line.text.strip()
    return len(text.split()) <= _LABEL_WORDS and not text.endswith((".", ";"))


def chart_heading(page_number: int) -> str:
    return f"[Chart on page {page_number}, printed text only]"
