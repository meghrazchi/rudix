"""Tables from words and ruling lines, for scans and for PDF text without ruling lines.

A table is only reported when its shape is clear: a grid of ruling lines, or at least three
rows whose short cells stand in the same columns. Everything else stays text.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from app.domains.documents.ocr.layout import is_rtl, mean_confidence, union, visual_rows
from app.domains.documents.ocr.page_image import Box, Rulings
from app.domains.documents.ocr.tesseract_cli import Word

_NUMBER = re.compile(r"[\s\d.,:%€$£+()/-]*\d[\s\d.,:%€$£+()/-]*")
_YEAR = re.compile(r"(?:19|20|13|14)\d\d")
_MIN_ROWS = 3
_MAX_CELL_WORDS = 4
Rows = list[list[str]]


@dataclass(frozen=True)
class TableGrid:
    box: Box
    rows: Rows
    row_boxes: list[Box]
    confidence: float


def is_number(text: str) -> bool:
    return bool(_NUMBER.fullmatch(text.strip()))


def _merge(values: Sequence[int], tolerance: int) -> list[int]:
    merged: list[int] = []
    for value in sorted(values):
        if not merged or value - merged[-1] > tolerance:
            merged.append(value)
    return merged


def ruled_boxes(rulings: Rulings) -> list[Box]:
    """Areas enclosed by at least three horizontal and two vertical connected lines."""
    boxes: list[tuple[Box, int, int]] = []
    groups: list[tuple[list[tuple[int, int, int]], list[tuple[int, int, int]]]] = []
    for vertical in rulings.vertical:
        x, top, bottom = vertical
        touching = [
            line
            for line in rulings.horizontal
            if line[1] - 6 <= x <= line[2] + 6 and top - 6 <= line[0] <= bottom + 6
        ]
        if not touching:
            continue
        rest = []
        verticals, horizontals = [vertical], touching
        for group in groups:
            if any(line in group[1] for line in horizontals):
                verticals = group[0] + verticals
                horizontals = group[1] + [line for line in horizontals if line not in group[1]]
            else:
                rest.append(group)
        groups = [*rest, (verticals, horizontals)]
    for verticals, horizontals in groups:
        columns = len(_merge([line[0] for line in verticals], 6))
        lines = len(_merge([line[0] for line in horizontals], 6))
        box = (
            float(min(line[1] for line in horizontals)), float(min(v[0] for v in horizontals)),
            float(max(line[2] for line in horizontals)), float(max(v[0] for v in horizontals)),
        )  # fmt: skip
        boxes.append((box, lines, columns))
    # A frame around text or a chart has two lines in one direction and is not a table.
    return [box for box, lines, columns in boxes if lines >= 3 and columns >= 3]


def _inside(box: Box, area: Box) -> bool:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return area[0] <= x <= area[2] and area[1] <= y <= area[3]


def inside(words: Sequence[Word], area: Box) -> list[Word]:
    return [word for word in words if _inside(word.box, area)]


def _cell_text(words: Sequence[Word]) -> str:
    parts: list[str] = []
    for row in visual_rows(words):
        rtl = is_rtl(" ".join(word.text for word in row))
        parts.extend(word.text for word in (reversed(row) if rtl else row))
    return " ".join(parts)


def _crossed(lines: Sequence[tuple[int, int, int]], position: int, at: float) -> bool:
    return any(abs(p - position) <= 8 and a <= at <= b for p, a, b in lines)


def ruled_table(area: Box, rulings: Rulings, words: Sequence[Word]) -> TableGrid | None:
    """The cells between the ruling lines of ``area``; a merged cell fills its first column."""
    x0, y0, x1, y1 = area
    ys = _merge(
        [y for y, a, b in rulings.horizontal if y0 - 6 <= y <= y1 + 6 and a < x1 and b > x0], 8
    )
    xs = _merge(
        [x for x, a, b in rulings.vertical if x0 - 6 <= x <= x1 + 6 and a < y1 and b > y0], 8
    )
    if len(xs) < 3 or len(ys) < 3:
        return None
    cells: dict[tuple[int, int], list[Word]] = {}
    for word in inside(words, area):
        middle, centre = (word.box[0] + word.box[2]) / 2, (word.box[1] + word.box[3]) / 2
        row = sum(1 for y in ys[1:-1] if y <= centre)
        column = sum(1 for x in xs[1:-1] if x <= middle)
        # A merged cell has no line to its left (above it): it belongs to its first column (row).
        while column and not _crossed(rulings.vertical, xs[column], centre):
            column -= 1
        while row and not _crossed(rulings.horizontal, ys[row], middle):
            row -= 1
        cells.setdefault((row, column), []).append(word)
    if not cells:
        return None
    rows = [
        [_cell_text(cells.get((r, c), [])) for c in range(len(xs) - 1)] for r in range(len(ys) - 1)
    ]
    boxes = [(x0, float(top), x1, float(bottom)) for top, bottom in itertools.pairwise(ys)]
    return _finish(rows, boxes, words=inside(words, area))


def _finish(rows: Rows, boxes: list[Box], *, words: Sequence[Word]) -> TableGrid | None:
    kept = [(row, box) for row, box in zip(rows, boxes, strict=True) if any(row)]
    used = [c for c in range(len(rows[0])) if any(row[c] for row, _ in kept)]
    if len(kept) < 2 or len(used) < 2:
        return None
    grid = [[row[c] for c in used] for row, _ in kept]
    if is_rtl(" ".join(cell for row in grid for cell in row)):
        grid = [row[::-1] for row in grid]
    kept_boxes = [box for _, box in kept]
    return TableGrid(union(kept_boxes), grid, kept_boxes, mean_confidence(words))


def _split_cells(row: Sequence[Word], gap: float) -> list[list[Word]]:
    cells = [[row[0]]]
    for previous, word in itertools.pairwise(row):
        if word.box[0] - previous.box[2] > gap:
            cells.append([word])
        else:
            cells[-1].append(word)
    return cells


def _columns(rows: Sequence[Sequence[Sequence[Word]]]) -> list[tuple[float, float]]:
    """Column spans: the cell spans of all rows, joined where they overlap."""
    spans = sorted((cell[0].box[0], cell[-1].box[2]) for row in rows for cell in row)
    merged = [list(spans[0])]
    for start, end in spans[1:]:
        if start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def _is_table(rows: Sequence[Sequence[Sequence[Word]]], columns: list[tuple[float, float]]) -> bool:
    if len(rows) < _MIN_ROWS or len(columns) < 2:
        return False
    cells = [cell for row in rows for cell in row]
    if len(cells) < 0.7 * len(rows) * len(columns):
        return False
    numeric = [0] * len(columns)
    for row in rows:
        for cell in row:
            index = next(i for i, (_, end) in enumerate(columns) if cell[0].box[0] < end)
            numeric[index] += is_number(" ".join(word.text for word in cell))
    if max(numeric[1:]) >= 0.6 * len(rows) and median(map(len, cells)) <= _MAX_CELL_WORDS:
        return True
    # Without a column of numbers only single words count, or pairs that do not fill their
    # column: lines of running text in narrow columns do.
    widths = [cell[-1].box[2] - cell[0].box[0] for cell in cells]
    widest = max(end - start for start, end in columns)
    typical = median(map(len, cells))
    return len(columns) > 2 and (typical <= 1 or (typical <= 2 and median(widths) < 0.75 * widest))


def aligned_tables(words: Sequence[Word]) -> list[TableGrid]:
    """Tables without ruling lines: consecutive rows of short cells in common columns."""
    if not words:
        return []
    height = median(word.box[3] - word.box[1] for word in words)
    split = [_split_cells(row, 1.3 * height) for row in visual_rows(words)]
    tables: list[TableGrid] = []
    run: list[list[list[Word]]] = []
    for row in [*split, []]:
        if len(row) >= 2 and (not run or _follows(run, row, height)):
            run.append(row)
            continue
        table = _aligned(run)
        if table is not None:
            tables.append(table)
        run = [row] if len(row) >= 2 else []
    return tables


def _follows(run: list[list[list[Word]]], row: list[list[Word]], height: float) -> bool:
    """The row is close enough and does not run across the columns found so far."""
    bottom = max(word.box[3] for cell in run[-1] for word in cell)
    if min(word.box[1] for cell in row for word in cell) - bottom > 3.5 * height:
        return False
    return len(_columns([*run, row])) >= len(_columns(run))


def _aligned(run: list[list[list[Word]]]) -> TableGrid | None:
    if not run:
        return None
    columns = _columns(run)
    if not _is_table(run, columns):
        return None
    rows, boxes = [], []
    for row in run:
        cells = [""] * len(columns)
        for cell in row:
            index = next(i for i, (_, end) in enumerate(columns) if cell[0].box[0] < end)
            cells[index] = " ".join(filter(None, [cells[index], _cell_text(cell)]))
        rows.append(cells)
        boxes.append(union([word.box for cell in row for word in cell]))
    return _finish(rows, boxes, words=[word for row in run for cell in row for word in cell])


def flatten_header(rows: Rows) -> Rows:
    """Join a header of two rows with merged cells, so each column has its full name.

    ``2024 | (merged)`` over ``Plan | Actual`` becomes ``2024 Plan | 2024 Actual``. Anything
    that is not clearly such a header is returned unchanged.
    """
    if len(rows) < 3 or len(rows[0]) < 3:
        return rows
    top, below = rows[0], rows[1]
    if "" not in top or any(is_number(cell) and not _YEAR.fullmatch(cell) for cell in below):
        return rows
    if any(not a and not b for a, b in zip(top, below, strict=True)):
        return rows
    # The second row must name the merged columns only: first column spans both rows.
    if below[0] or not any(is_number(cell) for cell in rows[2]):
        return rows
    header, group = [], ""
    for upper, lower in zip(top, below, strict=True):
        group = upper or group
        header.append(f"{group} {lower}".strip() if lower else upper)
    return [header, *rows[2:]]


def same_header(first: Sequence[str], second: Sequence[str]) -> bool:
    def key(row: Sequence[str]) -> list[str]:
        return [" ".join(cell.casefold().split()) for cell in row]

    return key(first) == key(second)
