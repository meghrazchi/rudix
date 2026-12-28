"""Small drawing helpers: text at a place, wrapped paragraphs, ruled tables."""

from __future__ import annotations

from collections.abc import Sequence

import fitz  # type: ignore[import-untyped]

WIDTH, HEIGHT = 595, 842
LEFT, RIGHT = 70, 525
Rows = Sequence[Sequence[str]]


def new_page(doc: fitz.Document) -> fitz.Page:
    return doc.new_page(width=WIDTH, height=HEIGHT)


def wrapped(text: str, width: float, size: float = 10.5, font: str = "helv") -> list[str]:
    lines = [""]
    for word in text.split():
        candidate = f"{lines[-1]} {word}".strip()
        if fitz.get_text_length(candidate, font, size) > width:
            lines.append(word)
        else:
            lines[-1] = candidate
    return lines


def paragraph(
    page: fitz.Page, y: float, text: str, *, x: float = LEFT, right: float = RIGHT,
    size: float = 10.5, font: str = "helv",
) -> float:  # fmt: skip
    """Draws the text and returns the y position below it."""
    for line in wrapped(text, right - x, size, font):
        page.insert_text((x, y), line, fontsize=size, fontname=font)
        y += size * 1.3
    return y + size * 0.7


def heading(page: fitz.Page, y: float, text: str, *, x: float = LEFT, size: float = 13) -> float:
    page.insert_text((x, y), text, fontsize=size, fontname="hebo")
    return y + size * 1.7


def item(page: fitz.Page, y: float, mark: str, text: str, *, x: float = LEFT) -> float:
    """A list item as word processors set it: the mark, a tab, and a hanging indent."""
    page.insert_text((x, y), mark, fontsize=10.5)
    return paragraph(page, y, text, x=x + 24) - 5


def table(
    page: fitz.Page, y: float, rows: Rows, edges: Sequence[float], *, height: float = 20,
    size: float = 9.5, skip: Sequence[tuple[int, int]] = (),
) -> float:  # fmt: skip
    """A ruled table; ``skip`` are cells (row, column) without a line above (merged down)."""
    for r in range(len(rows) + 1):
        for c in range(len(edges) - 1):
            if (r, c) not in skip:
                page.draw_line((edges[c], y + r * height), (edges[c + 1], y + r * height))
    for x in edges:
        page.draw_line((x, y), (x, y + len(rows) * height))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            page.insert_text((edges[c] + 4, y + r * height + 13), text, fontsize=size)
    return y + len(rows) * height + 22


def finish(doc: fitz.Document) -> bytes:
    data = bytes(doc.tobytes(garbage=3, deflate=True))
    doc.close()
    return data
