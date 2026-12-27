"""Tables in PDF text: without ruling lines, with two-row headers, and over two pages."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import fitz  # type: ignore[import-untyped]

from app.domains.documents.extraction.models import (
    BoundingBox,
    PageBox,
    TableBlock,
    TableCell,
)
from app.domains.documents.ocr.layout import overlaps
from app.domains.documents.ocr.tables import (
    aligned_tables,
    flatten_header,
    is_number,
    same_header,
)
from app.domains.documents.ocr.tesseract_cli import Word

_ALIGNED_CONFIDENCE = 0.8
_BOTTOM, _TOP = 0.8, 0.25
_SAME_EDGE = 0.03
_MIN_FILLED = 0.15


def page_fraction(page: Any, box: Sequence[float]) -> PageBox:
    """A box in page coordinates as fractions of the page as it is displayed."""
    rect = fitz.Rect(box)
    if page.rotation:
        rect = rect * page.rotation_matrix
        rect.normalize()
    width, height = max(1.0, page.rect.width), max(1.0, page.rect.height)

    def part(value: float, size: float) -> float:
        return round(min(1.0, max(0.0, value / size)), 5)

    return (
        part(rect.x0, width), part(rect.y0, height), part(rect.x1, width), part(rect.y1, height),
    )  # fmt: skip


def markdown(rows: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join([lines[0], "| " + " | ".join("---" for _ in rows[0]) + " |", *lines[1:]])


def with_rows(table: TableBlock, rows: Sequence[Sequence[str]], **changes: Any) -> TableBlock:
    """The table with other rows; cells, counts, and markdown follow."""
    return replace(
        table,
        row_count=len(rows),
        col_count=len(rows[0]),
        cells=tuple(
            TableCell(row=r, col=c, text=text)
            for r, row in enumerate(rows)
            for c, text in enumerate(row)
        ),
        json_data=tuple(tuple(row) for row in rows),
        markdown=markdown(rows),
        **changes,
    )


def is_drawing(table: TableBlock) -> bool:
    """Grid lines of a chart or a form look like a table with (nearly) empty cells."""
    filled = sum(bool(cell.text) for cell in table.cells)
    return filled < _MIN_FILLED * len(table.cells)


def tidy(table: TableBlock) -> TableBlock:
    """Give every column its complete header when the header has two rows."""
    rows = [list(row) for row in table.json_data]
    if len({len(row) for row in rows}) != 1:
        return table
    flat = flatten_header(rows)
    if len(flat) == len(rows):
        return table
    boxes = table.row_boxes
    if len(boxes) == len(rows):
        first, second = boxes[0], boxes[1]
        boxes = ((first[0], first[1], second[2], second[3]), *boxes[2:])
    return with_rows(table, flat, row_boxes=boxes)


def find_aligned_tables(
    page: Any, page_number: int, known: Sequence[Any], first_index: int
) -> list[TableBlock]:
    """Tables whose cells are only aligned, outside the ruled tables already found."""
    words = [
        Word(text, (x0, y0, x1, y1), 1.0)
        for x0, y0, x1, y1, text, *_ in page.get_text("words")
        if not any(overlaps((x0, y0, x1, y1), tuple(rect)) for rect in known)
    ]
    found = []
    for index, grid in enumerate(aligned_tables(words), start=first_index):
        base = TableBlock(
            page_number=page_number,
            table_index=index,
            row_count=0,
            col_count=0,
            cells=(),
            markdown="",
            json_data=(),
            caption=None,
            confidence=_ALIGNED_CONFIDENCE,
            extraction_engine="aligned_text",
            bbox=BoundingBox(*grid.box),
            page_box=page_fraction(page, grid.box),
            row_boxes=tuple(page_fraction(page, box) for box in grid.row_boxes),
        )
        found.append(tidy(with_rows(base, grid.rows)))
    return found


class ContinuedTables:
    """Repeats the header for a table that goes on at the top of the next page."""

    def __init__(self) -> None:
        self._last: TableBlock | None = None

    def add(self, page_number: int, tables: Sequence[TableBlock]) -> list[TableBlock]:
        """The tables of the next page, the first one with its header when it continues."""
        result = list(tables)
        last = self._last
        if result and last is not None and last.page_number == page_number - 1:
            first = min(result, key=lambda table: (table.page_box or (0, 1, 0, 0))[1])
            if _continues(last, first):
                rows = [last.json_data[0], *first.json_data]
                result[result.index(first)] = with_rows(first, rows)
        self._last = max(result, key=lambda t: (t.page_box or (0, 0, 0, 0))[3], default=None)
        return result


def _continues(last: TableBlock, first: TableBlock) -> bool:
    a, b = last.page_box, first.page_box
    if a is None or b is None or last.col_count != first.col_count or last.row_count < 2:
        return False
    if a[3] < _BOTTOM or b[1] > _TOP:
        return False
    if abs(a[0] - b[0]) > _SAME_EDGE or abs(a[2] - b[2]) > _SAME_EDGE:
        return False
    header, row, body = last.json_data[0], first.json_data[0], last.json_data[-1]
    if same_header(header, row) or any(map(is_number, header)):
        return False
    # Its first row looks like data: numbers stand where the rows before have numbers.
    numbers = [is_number(cell) for cell in body]
    return any(numbers) and numbers == [is_number(cell) for cell in row]
