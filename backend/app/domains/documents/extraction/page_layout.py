"""Reading order of a PDF page: pieces of one printed line, form rows, and block order.

A PDF stores text in the order the program wrote it. A tab splits "1." from its item and a
label from its value, and headers, text boxes, or headings can stand in the file after the
text they belong before. The rules here only use places on the page. They change the order of
the file where it cannot be the reading order and keep it everywhere else, because the file
order of columns and of text around pictures is usually right.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from itertools import pairwise
from statistics import median

from app.domains.documents.extraction.models import (
    PageBox,
    TableBlock,
    TextBlock,
    TextLine,
)
from app.domains.documents.ocr.layout import is_rtl, same_row, union

# Bullets of symbol fonts (private use) and the marks word processors use for lists.
SYMBOLS = str.maketrans(
    {
        "\uf0b7": "\u2022",
        "\uf0a7": "\u25aa",
        "\uf0d8": "\u2023",
        "\uf076": "\u2022",
        "\uf0fc": "\u2713",
        "\uf0e0": "\u2192",
    }
)
_LONE_BULLETS = {"o": "\u25e6", "\u00b7": "\u2022"}
_SUPERSCRIPTS = str.maketrans(
    "0123456789", "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"
)
_NOTE_MARK = re.compile(r"\d{1,3}(?:[,\s]+\d{1,3})*")
_MAX_LABEL_WORDS = 5
_LABEL_WIDTH = 0.75  # of the distance between the labels and the values
_SAME_EDGE = 3.0  # points
_MAX_ORDERED = 400

Placed = TextBlock | TableBlock


def raised_digits(text: str) -> str:
    """The number of a footnote or a power as raised digits: "125" with note 1 is not 1251."""
    return text.translate(_SUPERSCRIPTS) if _NOTE_MARK.fullmatch(text.strip()) else text


def _points(box: PageBox, size: tuple[float, float]) -> PageBox:
    return (box[0] * size[0], box[1] * size[1], box[2] * size[0], box[3] * size[1])


def _joined(parts: Sequence[TextLine]) -> TextLine:
    """Pieces of one printed line, from the side the script starts on."""
    texts = [part.text for part in parts]
    ordered = sorted(parts, key=lambda part: part.box[0], reverse=is_rtl(" ".join(texts)))
    first = ordered[0].text
    rest = [part.text for part in ordered[1:]]
    return TextLine(
        " ".join([_LONE_BULLETS.get(first, first), *rest]), union([p.box for p in parts])
    )


def _is_beside(before: PageBox, box: PageBox) -> bool:
    apart = box[0] >= before[2] - 1 or box[2] <= before[0] + 1
    return apart and same_row(before, box)


def join_pieces(block: TextBlock, size: tuple[float, float]) -> TextBlock:
    """One line for pieces that follow each other in the file and stand in one row."""
    if len(block.lines) < 2:
        return block
    groups = [[block.lines[0]]]
    for before, line in pairwise(block.lines):
        if _is_beside(_points(before.box, size), _points(line.box, size)):
            groups[-1].append(line)
        else:
            groups.append([line])
    if len(groups) == len(block.lines):
        return block
    return with_lines(block, [g[0] if len(g) == 1 else _joined(g) for g in groups])


def with_lines(block: TextBlock, lines: Sequence[TextLine]) -> TextBlock:
    return replace(block, text="\n".join(line.text for line in lines), lines=tuple(lines))


@dataclass(frozen=True)
class _Single:
    """A block of one line: a label, a value, or a short text."""

    index: int
    line: TextLine
    box: PageBox


def join_form_rows(items: Sequence[Placed], size: tuple[float, float]) -> list[Placed]:
    """``label value`` in one line for rows of a form.

    Only blocks of one line take part: rows that stand apart. Two addresses side by side are
    blocks of several lines and stay as they are.
    """
    singles = [
        _Single(index, item.lines[0], _points(item.lines[0].box, size))
        for index, item in enumerate(items)
        if isinstance(item, TextBlock) and len(item.lines) == 1
    ]
    rows: list[list[_Single]] = []
    for single in sorted(singles, key=lambda s: (s.box[1] + s.box[3], s.box[0])):
        if rows and same_row(rows[-1][-1].box, single.box):
            rows[-1].append(single)
        else:
            rows.append([single])
    forms = [row for row in rows if len(row) > 1 and _is_label(row)]
    columns = [row for row in forms if sum(_same_columns(row, other) for other in forms) > 1]
    joined: dict[int, TextLine] = {}
    dropped: set[int] = set()
    for row in columns:
        indexes = sorted(single.index for single in row)
        joined[indexes[0]] = _joined([single.line for single in row])
        dropped.update(indexes[1:])
    return [
        with_lines(item, [joined[index]])
        if isinstance(item, TextBlock) and index in joined
        else item
        for index, item in enumerate(items)
        if index not in dropped
    ]


def _is_label(row: Sequence[_Single]) -> bool:
    """The first cell is short and ends well before the next one starts."""
    cells = sorted(row, key=lambda s: s.box[0])
    if is_rtl(" ".join(cell.line.text for cell in cells)):
        cells.reverse()
    label, value = cells[0], cells[1]
    distance = abs(value.box[0] - label.box[0])
    width = label.box[2] - label.box[0]
    return len(label.line.text.split()) <= _MAX_LABEL_WORDS and width <= _LABEL_WIDTH * distance


def _same_columns(row: Sequence[_Single], other: Sequence[_Single]) -> bool:
    """Every cell but the last starts (in right-to-left text ends) where the other's does."""
    if len(row) != len(other):
        return False
    pairs = list(zip(row, other, strict=True))
    return any(
        all(abs(a.box[side] - b.box[side]) <= _SAME_EDGE for a, b in pairs) for side in (0, 2)
    )


def _outline(item: Placed) -> PageBox:
    if isinstance(item, TableBlock):
        return item.page_box or (0.0, 1.0, 1.0, 1.0)
    return union([line.box for line in item.lines])


def in_reading_order(items: Sequence[Placed], size: tuple[float, float]) -> list[Placed]:
    """The blocks in file order, except that a block waits for those above it in its column.

    A block between columns above and below it (a wide figure text in the middle of a page)
    gives no order: the columns may run around it, so it keeps its place in the file.
    """
    if not 2 <= len(items) <= _MAX_ORDERED:
        return list(items)
    boxes = [_points(_outline(item), size) for item in items]
    slack = 0.3 * median(_line_height(item, box) for item, box in zip(items, boxes, strict=True))
    above: list[set[int]] = [
        {j for j, other in enumerate(boxes) if j != i and _is_above(other, box, slack)}
        for i, box in enumerate(boxes)
    ]
    if all(max(waits, default=-1) < index for index, waits in enumerate(above)):
        return list(items)
    for index in range(len(items)):
        over = _in_columns(above[index], boxes)
        under = _in_columns({j for j, waits in enumerate(above) if index in waits}, boxes)
        if over and under:
            above[index] -= over
            for j in under:
                above[j].discard(index)
    order: list[int] = []
    waiting = list(range(len(items)))
    done: set[int] = set()
    while waiting:
        chosen = next(index for index in waiting if above[index] <= done)
        waiting.remove(chosen)
        done.add(chosen)
        order.append(chosen)
    return [items[index] for index in order]


def _line_height(item: Placed, box: PageBox) -> float:
    count = len(item.lines) if isinstance(item, TextBlock) else item.row_count
    return (box[3] - box[1]) / max(1, count)


def _is_above(upper: PageBox, lower: PageBox, slack: float) -> bool:
    """``upper`` ends before ``lower`` starts and shares a part of its width. The order of
    the tops makes a circle impossible."""
    if upper[3] > lower[1] + slack or upper[1] >= lower[1]:
        return False
    shared = min(upper[2], lower[2]) - max(upper[0], lower[0])
    return shared > 0.1 * min(upper[2] - upper[0], lower[2] - lower[0])


def _in_columns(indexes: set[int], boxes: Sequence[PageBox]) -> set[int]:
    """Those of the blocks that stand next to another one of them."""
    return {
        i
        for i in indexes
        if any(
            (boxes[i][2] <= boxes[j][0] or boxes[j][2] <= boxes[i][0])
            and min(boxes[i][3], boxes[j][3]) > max(boxes[i][1], boxes[j][1])
            for j in indexes
        )
    }
