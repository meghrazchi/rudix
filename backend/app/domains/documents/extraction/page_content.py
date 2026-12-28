"""The final text of a page with the place of every line, from the text layer and OCR.

``PageContent.blocks`` lists the lines and table rows in text order as ``{"text", "bbox"}``
with ``bbox`` as fractions 0 to 1 of the displayed page (origin top left). Joined without
white space, the block texts equal the page text, so a chunk finds its boxes by its
characters.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.domains.documents.extraction.models import (
    BoundingBox,
    PageBox,
    PageExtractionResult,
    TableBlock,
    image_reference,
    page_to_section,
)
from app.domains.documents.extraction.pdf_tables import with_rows
from app.domains.documents.ocr.charts import chart_heading, find_chart
from app.domains.documents.ocr.layout import Line
from app.domains.documents.ocr.need import is_broken_text

_OCR_ENGINE = "tesseract"
_USABLE_CONFIDENCE = 0.6
_CONTEXT_CHARS = 300
_SCAN_SHARE = 0.6


@dataclass(frozen=True)
class Piece:
    text: str
    box: PageBox | None


Part = list[Piece]


@dataclass
class PageContent:
    text: str
    blocks: list[dict[str, Any]] | None = None
    tables: list[TableBlock] = field(default_factory=list)
    table_context: str | None = None
    ocr_tables: int = 0


def _squeezed(text: str) -> str:
    return "".join(text.split())


def _content(
    parts: Sequence[Part], tables: list[TableBlock], *, text: str | None = None
) -> PageContent:
    joined = "\n\n".join("\n".join(piece.text for piece in part) for part in parts)
    pieces = [piece for part in parts for piece in part]
    blocks = None
    # Without a box for every line the text could not be matched reliably: no boxes at all.
    if pieces and all(piece.box is not None for piece in pieces):
        blocks = [{"text": piece.text, "bbox": list(piece.box or ())} for piece in pieces]
    return PageContent(text if text is not None else joined, blocks, tables)


def _fraction(page: PageExtractionResult, box: BoundingBox | None) -> PageBox | None:
    if box is None or page.page_width <= 0 or page.page_height <= 0:
        return None
    width, height = page.page_width, page.page_height
    x0, y0, x1, y1 = (
        round(min(1.0, max(0.0, value)), 5)
        for value in (box.x0 / width, box.y0 / height, box.x1 / width, box.y1 / height)
    )
    return (x0, y0, x1, y1)


def _table_part(table: TableBlock, place: PageBox | None) -> Part:
    lines = table.markdown.strip().split("\n")
    if len(lines) < 2:
        return [Piece(table.markdown.strip(), place)]
    # The separator line belongs to the header row.
    rows = ["\n".join(lines[:2]), *lines[2:]]
    boxes: Sequence[PageBox | None] = table.row_boxes
    if len(boxes) != len(rows):
        boxes = [place] * len(rows)
    return [Piece(text, box) for text, box in zip(rows, boxes, strict=True)]


def _layout_parts(page: PageExtractionResult) -> list[Part]:
    """Text and tables in reading order."""
    parts: list[Part] = []
    for block in page.reading_order():
        if isinstance(block, TableBlock):
            if block.markdown.strip():
                place = block.page_box or _fraction(page, block.bbox)
                parts.append(_table_part(block, place))
            continue
        text = block.text.strip()
        if not text:
            continue
        if _squeezed("".join(line.text for line in block.lines)) == _squeezed(text):
            parts.append([Piece(line.text, line.box) for line in block.lines])
        else:
            parts.append([Piece(text, _fraction(page, block.bbox))])
    return parts


def _with_chart(parts: list[Part], page_number: int) -> list[Part] | None:
    """The text parts with the labels of a drawn chart together under a heading."""
    pieces = [piece for part in parts for piece in part if not piece.text.startswith("| ")]
    if any(piece.box is None for piece in pieces):
        return None
    lines = [Line(piece.text, piece.box or (0, 0, 0, 0), 1.0) for piece in pieces]
    chart = find_chart(lines)
    if chart is None:
        return None
    members = {id(pieces[index]) for index in chart.lines}
    heading = Piece(chart_heading(page_number), chart.box)
    chart_part = [heading, *(pieces[index] for index in chart.lines)]
    result: list[Part] = []
    placed = False
    for part in parts:
        rest = [piece for piece in part if id(piece) not in members]
        if len(rest) < len(part) and not placed:
            result.append(chart_part)
            placed = True
        if rest:
            result.append(rest)
    return result


def native_content(page: PageExtractionResult, *, charts: bool = True) -> PageContent:
    """The text layer alone; the text is exactly that of ``page_to_section``."""
    parts = _layout_parts(page)
    rearranged = _with_chart(parts, page.page_number) if charts else None
    references: list[Part] = [
        [Piece(image_reference(image), _fraction(page, image.bbox))] for image in page.image_blocks
    ]
    everything = [*(rearranged or parts), *references]
    text = None if rearranged is not None else page_to_section(page).text
    content = _content(everything, page.table_blocks, text=text)
    context = " ".join(b.text.strip() for b in page.text_blocks if b.text.strip())
    content.table_context = context[:_CONTEXT_CHARS] or None
    return content


def with_repeated_header(content: PageContent, table: TableBlock, whole: TableBlock) -> None:
    """The text of a page whose first ``table`` goes on from the page before: its rows stand
    under the header of ``whole``, not under a data row that looks like one."""
    old, new = table.markdown.strip(), whole.markdown.strip()
    if old not in content.text:
        return
    content.text = content.text.replace(old, new, 1)
    first = "\n".join(old.split("\n")[:2])
    lines = new.split("\n")
    for index, block in enumerate(content.blocks or ()):
        if block["text"] == first and content.blocks is not None:
            header = {**block, "text": "\n".join(lines[:2])}
            content.blocks[index : index + 1] = [header, {**block, "text": lines[2]}]
            return


def _ocr_tables(
    data: Sequence[Mapping[str, Any]], page: PageExtractionResult, first_index: int
) -> list[TableBlock]:
    tables = []
    for index, item in enumerate(data, start=first_index):
        x0, y0, x1, y1 = item["bbox"]
        width, height = page.page_width, page.page_height
        base = TableBlock(
            page_number=page.page_number,
            table_index=index,
            row_count=0,
            col_count=0,
            cells=(),
            markdown="",
            json_data=(),
            caption=None,
            confidence=float(item["confidence"]),
            extraction_engine=_OCR_ENGINE,
            bbox=BoundingBox(x0 * width, y0 * height, x1 * width, y1 * height),
            page_box=(x0, y0, x1, y1),
            row_boxes=tuple((a, b, c, d) for a, b, c, d in item["row_boxes"]),
        )
        tables.append(with_rows(base, item["rows"]))
    return tables


def _pieces(blocks: Sequence[Mapping[str, Any]]) -> Part:
    return [Piece(block["text"], tuple(block["bbox"])) for block in blocks]


def ocr_content(page: PageExtractionResult, result: Any, *, min_chars: int) -> PageContent:
    """The recognized page, unless the text layer is the better one."""
    native = native_content(page)
    text = str(result.text or "")
    if result.status != "completed" or not text.strip():
        return native
    if page.char_count >= min_chars:
        # A text layer taken for broken is only given up for a clearly readable result.
        sure = result.confidence is None or result.confidence >= _USABLE_CONFIDENCE
        if not sure or is_broken_text(text):
            return native
    tables = _ocr_tables(result.tables, page, 0)
    blocks = [dict(block) for block in result.blocks] or None
    context = " ".join(text.split("| ", 1)[0].split())[:_CONTEXT_CHARS]
    return PageContent(text.strip(), blocks, tables, context or None, len(tables))


def picture_content(page: PageExtractionResult, result: Any | None) -> PageContent:
    """The text layer with the text of each picture where the picture stands."""
    native = native_content(page)
    pictures = result.pictures if result is not None else []
    if not pictures or (page.char_count and native.blocks is None):
        return native
    parts = _layout_parts(page)
    parts = _with_chart(parts, page.page_number) or parts
    tables = list(page.table_blocks)
    for picture in sorted(pictures, key=lambda item: item["bbox"][1]):
        read = [_pieces(blocks) for blocks in picture["parts"]]
        tables += _ocr_tables(picture["tables"], page, len(tables))
        if _area(tuple(picture["bbox"])) > _SCAN_SHARE:
            # Stamps and page numbers of the text layer go to their height in the scan.
            for stamp in parts:
                read.insert(_position(read, stamp[0].box), stamp)
            parts = read
            continue
        if not picture["chart"]:
            heading = f"[Text of a picture on page {page.page_number}]"
            read[0].insert(0, Piece(heading, tuple(picture["bbox"])))
        position = _position(parts, tuple(picture["bbox"]))
        parts[position:position] = read
    # Pictures that gave text need no placeholder line any more; a scanned page may consist
    # of many image strips.
    scanned = any(_area(tuple(picture["bbox"])) > _SCAN_SHARE for picture in pictures)
    rest = [] if scanned else page.image_blocks[len(pictures) :]
    references: list[Part] = [
        [Piece(image_reference(image), _fraction(page, image.bbox))] for image in rest
    ]
    content = _content([*parts, *references], tables)
    content.table_context = native.table_context
    content.ocr_tables = len(tables) - len(page.table_blocks)
    return content


def _area(box: PageBox) -> float:
    return (box[2] - box[0]) * (box[3] - box[1])


def _position(parts: Sequence[Part], box: PageBox | None) -> int:
    """Before the first part below the top of the picture in the same column, else last."""
    for index, part in enumerate(parts):
        first = part[0].box
        if first is None or box is None:
            continue
        beside = min(first[2], box[2]) > max(first[0], box[0])
        if beside and first[1] >= box[1]:
            return index
    return len(parts)
