"""Text blocks and tables of a PDF page in reading order."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import fitz  # type: ignore[import-untyped]

from app.domains.documents.extraction.models import (
    BoundingBox,
    PageBox,
    TableBlock,
    TextBlock,
    TextLine,
)
from app.domains.documents.extraction.page_layout import (
    SYMBOLS,
    Placed,
    in_reading_order,
    join_form_rows,
    join_pieces,
    raised_digits,
)
from app.domains.documents.extraction.pdf_rtl import reading_text, right_to_left
from app.domains.documents.extraction.pdf_tables import page_fraction

_RAISED = 1  # span flag


def _line_text(spans: Sequence[dict[str, Any]]) -> str:
    text = ""
    for span in spans:
        part = str(span.get("text", ""))
        raised = int(span.get("flags", 0)) & _RAISED and text[-1:].strip()
        text += raised_digits(part) if raised else part
    return text.translate(SYMBOLS).strip()


def _text_blocks(page: Any) -> list[dict[str, Any]]:
    """The text blocks of the page, with right-to-left lines in the order they are read."""
    blocks = page.get_text("dict", flags=fitz.TEXTFLAGS_BLOCKS)["blocks"]
    turned = [
        (i, j)
        for i, block in enumerate(blocks)
        for j, line in enumerate(block.get("lines", ()))
        if right_to_left(line)
    ]
    if turned:
        letters = page.get_text("rawdict", flags=fitz.TEXTFLAGS_BLOCKS)["blocks"]
        for i, j in turned:
            text = reading_text(letters[i]["lines"][j]["spans"])
            blocks[i]["lines"][j]["spans"] = [{"text": text}]
    return [block for block in blocks if block["type"] == 0]


def _table_of(box: PageBox, tables: Sequence[PageBox]) -> int | None:
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    for index, (x0, y0, x1, y1) in enumerate(tables):
        if x0 <= x <= x1 and y0 <= y <= y1:
            return index
    return None


def ordered_text(
    page: Any, page_number: int, tables: Sequence[TableBlock]
) -> tuple[list[TextBlock], list[TableBlock], float]:
    """The text blocks without the words of the tables, the tables with their position
    between the blocks, and the area of the text."""
    places = [table.page_box or (0.0, 0.0, 0.0, 0.0) for table in tables]
    size = (max(1.0, page.rect.width), max(1.0, page.rect.height))
    # In file order; a table stands where its first words stand.
    items: list[Placed] = []
    waiting = dict(enumerate(tables))
    area = 0.0
    for block in _text_blocks(page):
        lines = []
        for line in block["lines"]:
            text = _line_text(line["spans"])
            if not text:
                continue
            box = page_fraction(page, line["bbox"])
            index = _table_of(box, places)
            if index is None:
                lines.append(TextLine(text, box))
            elif index in waiting:
                items.append(waiting.pop(index))
        if not lines:
            continue
        x0, y0, x1, y1 = block["bbox"]
        area += max(0.0, x1 - x0) * max(0.0, y1 - y0)
        text_block = TextBlock(
            page_number=page_number,
            text="\n".join(line.text for line in lines),
            bbox=BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1),
            block_type="text",
            confidence=1.0,
            lines=tuple(lines),
        )
        items.append(join_pieces(text_block, size))
    items += waiting.values()
    blocks: list[TextBlock] = []
    placed: list[TableBlock] = []
    for item in in_reading_order(join_form_rows(items, size), size):
        if isinstance(item, TextBlock):
            blocks.append(item)
        else:
            placed.append(replace(item, position=len(blocks)))
    return blocks, placed, area
