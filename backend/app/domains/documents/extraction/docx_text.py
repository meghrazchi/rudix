"""Text of a DOCX file in document order, with what Word shows but does not store as text.

List numbers and bullets come from the numbering part, headings from styles and outline
levels, merged cells from the table grid. Text in content controls, accepted insertions, text
boxes, and notes stands outside the runs of a paragraph; deleted text is left out.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from docx.oxml import parse_xml
from docx.oxml.ns import qn

from app.domains.documents.extraction.docx_numbering import Numbering, Styles, value_of
from app.domains.documents.extraction.page_layout import raised_digits
from app.domains.documents.extraction.pdf_tables import MAX_REPEATED, markdown
from app.domains.documents.ocr.tables import flatten_header

_BREAKS = {"tab": "\t", "br": "\n", "cr": "\n", "noBreakHyphen": "-"}
# Removed text, field codes, and properties.
_HIDDEN = frozenset({"del", "moveFrom", "instrText", "delText", "pPr", "rPr", "sdtPr", "sdtEndPr"})
_CONTAINERS = frozenset({"sdt", "sdtContent", "ins", "moveTo", "customXml", "smartTag"})
_NOTES = {"footnoteReference": "footnote", "endnoteReference": "endnote"}
# More cells than that are not laid out on a grid: a small file can ask for billions.
_MAX_GRID = 2_000_000
_CONTENTS_LINE = re.compile(r"toc \d", re.IGNORECASE)


@dataclass(frozen=True)
class DocxBlock:
    text: str
    # 1 is the document title, 2 the style "Heading 1"; None for other text.
    heading_level: int | None = None


def _name(element: Any) -> str:
    tag = element.tag
    return tag.rpartition("}")[2] if isinstance(tag, str) else ""


def _children(element: Any) -> Iterator[Any]:
    """The children, with the content of controls and tracked insertions in their place."""
    for child in element:
        if _name(child) in _CONTAINERS:
            yield from _children(child)
        else:
            yield child


@dataclass
class _Found:
    """What stands beside the text of a paragraph: boxes and notes, in order."""

    boxes: list[Any] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class DocxReader:
    def __init__(self, document: Any) -> None:
        self._body = document.element.body
        self._styles = Styles(document.styles.element)
        self._numbering = Numbering(_part(document, "numbering"), self._styles)
        self._notes = {
            kind: {note.get(qn("w:id")): note for note in part if note.get(qn("w:type")) is None}
            for kind in ("footnote", "endnote")
            if (part := _part(document, f"{kind}s")) is not None
        }
        self._note_count = 0

    def blocks(self) -> Iterator[DocxBlock]:
        yield from self._blocks(self._body)

    def _blocks(self, parent: Any) -> Iterator[DocxBlock]:
        for child in _children(parent):
            found = _Found()
            if _name(child) == "p":
                block = self._paragraph(child, found)
                if block is not None:
                    yield block
            elif _name(child) == "tbl":
                yield from self._table(child, found)
            for box in found.boxes:
                yield from self._blocks(box)
            yield from (DocxBlock(note) for note in found.notes)

    # -- paragraphs --------------------------------------------------------------------------

    def _paragraph(self, element: Any, found: _Found) -> DocxBlock | None:
        style = value_of(element.find(f"{qn('w:pPr')}/{qn('w:pStyle')}"))
        # The table of contents repeats every heading with a page number.
        if _CONTENTS_LINE.fullmatch(self._styles.name(style)):
            return None
        mark = self._numbering.mark(element, style)
        text = self._text(element, found).strip()
        if not text:
            return None
        if mark:
            text = f"{mark} {text}"
        level = self._styles.heading_level(element, style)
        return DocxBlock(" ".join(text.split()) if level else text, level)

    def _text(self, element: Any, found: _Found) -> str:
        parts: list[str] = []
        for child in element:
            name = _name(child)
            if name == "t":
                parts.append(child.text or "")
            elif name in _BREAKS:
                parts.append(_BREAKS[name])
            elif name in _NOTES:
                parts.append(self._note(_NOTES[name], child.get(qn("w:id")), found))
            elif name == "txbxContent":
                found.boxes.append(child)
            elif name == "AlternateContent":
                # The same picture or box in a new and an old notation.
                parts.append(self._text(child[0], found) if len(child) else "")
            elif name not in _HIDDEN:
                parts.append(self._text(child, found))
        return "".join(parts)

    def _note(self, kind: str, key: str | None, found: _Found) -> str:
        note = self._notes.get(kind, {}).get(key)
        if note is None:
            return ""
        self._note_count += 1
        text = " ".join(self._text(note, _Found()).split())
        if text:
            found.notes.append(f"[Note {self._note_count}] {text}")
        return raised_digits(str(self._note_count))

    # -- tables ------------------------------------------------------------------------------

    def _table(self, table: Any, found: _Found) -> Iterator[DocxBlock]:
        rows = [
            list(self._cells(row))
            for row in _children(table)
            if _name(row) == "tr" and row.find(f"{qn('w:trPr')}/{qn('w:del')}") is None
        ]
        width = max((sum(span for _, span in row) for row in rows), default=0)
        if len(rows) == 1 or width == 1:
            # A frame or a layout of columns, not data.
            for row in rows:
                for cell, _span in row:
                    if cell is not None:
                        yield from self._blocks(cell)
            return
        if len(rows) * width > _MAX_GRID:
            for row in rows:
                line = [self._cell_text(cell, found) for cell, _ in row if cell is not None]
                if any(line):
                    yield DocxBlock(" | ".join(filter(None, line)))
            return
        grid: list[list[str]] = []
        starts: dict[int, int] = {}
        for number, row in enumerate(rows):
            texts: list[str] = []
            for cell, span in row:
                column = len(texts)
                if cell is not None and _goes_on(cell):
                    start = starts.get(column, 0)
                    label = grid[start][column] if start and column < len(grid[start]) else ""
                    texts.append(label if len(label) <= MAX_REPEATED else "")
                else:
                    starts[column] = number
                    texts.append("" if cell is None else self._cell_text(cell, found))
                texts += [""] * (span - 1)
            grid.append(texts + [""] * (width - len(texts)))
        grid = [row for row in grid if any(row)]
        if grid:
            yield DocxBlock(markdown(flatten_header(grid)))

    def _cells(self, row: Any) -> Iterator[tuple[Any | None, int]]:
        """The cells with the number of grid columns each fills; None is left out space."""
        before = value_of(row.find(f"{qn('w:trPr')}/{qn('w:gridBefore')}"))
        yield from ((None, 1) for _ in range(_small(before, 0)))
        for cell in _children(row):
            if _name(cell) == "tc":
                yield cell, _small(value_of(cell.find(f"{qn('w:tcPr')}/{qn('w:gridSpan')}")), 1)

    def _cell_text(self, cell: Any, found: _Found) -> str:
        parts = []
        for child in _children(cell):
            if _name(child) == "p":
                block = self._paragraph(child, found)
                parts.append(block.text if block else "")
            elif _name(child) == "tbl":
                for row in _children(child):
                    texts = [
                        self._cell_text(c, found) for c, _ in self._cells(row) if c is not None
                    ]
                    parts.append(", ".join(filter(None, texts)))
        return " ".join(" ".join(parts).split()).replace("|", "\\|")


def _small(value: str | None, default: int) -> int:
    """A count from the file; Word allows 63 columns."""
    return min(int(value), 63) if value and value.isdecimal() else default


def _goes_on(cell: Any) -> bool:
    """The cell belongs to the one above it."""
    merge = cell.find(f"{qn('w:tcPr')}/{qn('w:vMerge')}")
    return merge is not None and value_of(merge) != "restart"


def _part(document: Any, name: str) -> Any | None:
    """The root element of a part such as ``numbering``; None when it is missing or damaged,
    because the text of the document can be read without it."""
    for relation in document.part.rels.values():
        if relation.reltype.endswith(f"/{name}") and not relation.is_external:
            try:
                return parse_xml(relation.target_part.blob)
            except SyntaxError:
                return None
    return None
