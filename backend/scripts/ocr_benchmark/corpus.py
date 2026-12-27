"""Benchmark PDFs with known truth, generated with PyMuPDF only (deterministic, no network).

Scans are pages rendered to an image, degraded (resolution, rotation, noise), and stored as
the only content of a PDF page. They are cleaner than paper that went through a scanner.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import fitz  # type: ignore[import-untyped]
import numpy as np

from scripts.ocr_benchmark import texts as t

WIDTH, HEIGHT = 595, 842
_CSS = (
    "* {font-family: sans-serif; font-size: 11px; line-height: 1.35} p {margin: 0 0 9px 0}"
    " .serif {font-family: serif} .small, .small * {font-size: 7px}"
)


@dataclass
class Case:
    name: str
    group: str
    pages: int = 1
    language: str | None = None  # what the uploader told us; None: not known
    text: str | None = None
    tables: list[list[list[str]]] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)


Builder = Callable[[], fitz.Document]


def _html(paragraphs: list[str], *, css: str = "", rtl: bool = False) -> str:
    direction = ' dir="rtl"' if rtl else ""
    body = "".join(f"<p{direction}>{p}</p>" for p in paragraphs)
    return f'<div class="{css}">{body}</div>'


def _page(doc: fitz.Document) -> fitz.Page:
    return doc.new_page(width=WIDTH, height=HEIGHT)


def _box(page: fitz.Page, rect: tuple[float, float, float, float], html: str) -> None:
    page.insert_htmlbox(fitz.Rect(rect), html, css=_CSS)


def _text(paragraphs: list[str], *, css: str = "", rtl: bool = False) -> fitz.Document:
    doc = fitz.open()
    _box(_page(doc), (60, 70, 535, 780), _html(paragraphs, css=css, rtl=rtl))
    return doc


def _columns() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    _box(page, (50, 70, 285, 780), _html(t.COLUMN_LEFT))
    _box(page, (310, 70, 545, 780), _html(t.COLUMN_RIGHT))
    return doc


def _draw_table(
    page: fitz.Page, rows: list[list[str]], *, top: float, lines: bool, widths: list[float],
    row_height: float = 22,
) -> float:  # fmt: skip
    left = 70.0
    for r, row in enumerate(rows):
        x, y = left, top + r * row_height
        for text, width in zip(row, widths, strict=True):
            page.insert_text(
                (x + 5, y + 15), text, fontsize=10, fontname="hebo" if not r else "helv"
            )
            x += width
    bottom = top + len(rows) * row_height
    if lines:
        for r in range(len(rows) + 1):
            y = top + r * row_height
            page.draw_line((left, y), (left + sum(widths), y), width=0.8)
        for c in range(len(widths) + 1):
            x = left + sum(widths[:c])
            page.draw_line((x, top), (x, bottom), width=0.8)
    return bottom


def _table(*, lines: bool) -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    _box(page, (60, 60, 535, 130), _html([t.EN[0]]))
    bottom = _draw_table(page, t.TABLE, top=150, lines=lines, widths=[140, 80, 100, 90])
    _box(page, (60, bottom + 25, 535, bottom + 120), _html([t.EN[1]]))
    return doc


def _merged() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    left, top, height = 70.0, 90.0, 22.0
    widths = [100.0, 80.0, 80.0, 80.0, 80.0]
    xs = [left + sum(widths[:i]) for i in range(len(widths) + 1)]
    rows = len(t.MERGED) + 1
    for text, x in zip(t.MERGED_TOP, (xs[0], xs[1], xs[3]), strict=True):
        page.insert_text((x + 5, top + 15), text, fontsize=10, fontname="hebo")
    for c, text in enumerate(("Plan", "Actual", "Plan", "Actual"), start=1):
        page.insert_text((xs[c] + 5, top + height + 15), text, fontsize=10, fontname="hebo")
    for r, row in enumerate(t.MERGED[1:], start=2):
        for x, text in zip(xs, row, strict=False):
            page.insert_text((x + 5, top + r * height + 15), text, fontsize=10)
    for r in range(rows + 1):
        start = xs[1] if r == 1 else xs[0]
        page.draw_line((start, top + r * height), (xs[-1], top + r * height), width=0.8)
    for c, x in enumerate(xs):
        start_y = top + height if c in (2, 4) else top
        page.draw_line((x, start_y), (x, top + rows * height), width=0.8)
    return doc


def _split_table() -> fitz.Document:
    doc = fitz.open()
    widths = [140.0, 100.0, 90.0, 90.0]
    first = [t.SPLIT_HEAD, *t.SPLIT_ROWS[:14]]
    _draw_table(_page(doc), first, top=842 - 60 - 22 * len(first), lines=True, widths=widths)
    _draw_table(_page(doc), t.SPLIT_ROWS[14:], top=60, lines=True, widths=widths)
    return doc


def _draw_chart(page: fitz.Page, *, top: float = 90) -> None:
    left, right, base = 110.0, 480.0, top + 230
    page.insert_text((200, top), t.CHART_TITLE, fontsize=13, fontname="hebo")
    for tick in range(0, 61, 20):
        y = base - tick * 3
        page.draw_line((left, y), (right, y), color=(0.8, 0.8, 0.8), width=0.6)
        page.insert_text((left - 20, y + 3), str(tick), fontsize=9)
    page.draw_line((left, base), (left, top + 40), width=1)
    page.draw_line((left, base), (right, base), width=1)
    for index, (name, value) in enumerate(t.CHART_BARS):
        x = left + 25 + index * 88
        page.draw_rect((x, base - value * 3, x + 45, base), color=None, fill=(0.2, 0.45, 0.7))
        page.insert_text((x + 16, base - value * 3 - 5), str(value), fontsize=10)
        page.insert_text((x + 8, base + 15), name, fontsize=10)
    page.insert_text((270, base + 35), t.CHART_X, fontsize=10)
    page.insert_text((70, base - 60), t.CHART_Y, fontsize=10, rotate=90)
    page.draw_rect((400, top + 12, 410, top + 22), color=None, fill=(0.2, 0.45, 0.7))
    page.insert_text((415, top + 21), t.CHART_LEGEND, fontsize=9)
    page.insert_text((110, base + 65), t.CHART_CAPTION, fontsize=10)


def _chart() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    _draw_chart(page)
    _box(page, (60, 430, 535, 600), _html([t.EN[1]]))
    return doc


def render(doc: fitz.Document, *, dpi: int, angle: float = 0, noise: float = 0) -> list[bytes]:
    """The pages as JPEG images; ``angle`` in degrees, ``noise`` as a standard deviation."""
    images = []
    for index, page in enumerate(doc):
        matrix = fitz.Matrix(dpi / 72, dpi / 72).prerotate(angle)
        pixmap = page.get_pixmap(matrix=matrix, colorspace=fitz.csGRAY, alpha=False)
        if noise:
            rng = np.random.default_rng(7 + index)
            shape = (pixmap.height, pixmap.width)
            grey = np.frombuffer(pixmap.samples, np.uint8).reshape(pixmap.height, pixmap.stride)
            values = grey[:, : pixmap.width] * 0.75 + 45 + rng.normal(0, noise, shape)
            speckle = rng.random(shape)
            values[speckle < 0.004] = 0
            values[speckle > 0.996] = 255
            data = np.clip(values, 0, 255).astype(np.uint8).tobytes()
            pixmap = fitz.Pixmap(fitz.csGRAY, pixmap.width, pixmap.height, data, False)
        images.append(pixmap.tobytes("jpeg", jpg_quality=85))
    return images


def scan(doc: fitz.Document, **options: float) -> fitz.Document:
    dpi = int(options.pop("dpi", 200))
    out = fitz.open()
    for image in render(doc, dpi=dpi, **options):
        pixmap = fitz.Pixmap(image)
        page = out.new_page(width=pixmap.width * 72 / dpi, height=pixmap.height * 72 / dpi)
        page.insert_image(page.rect, stream=image)
    return out


def _striped_scan() -> fitz.Document:
    """One scanned page stored as four image strips, as many scanners write it."""
    source, out = _text(t.EN), fitz.open()
    page = _page(out)
    for part in range(4):
        clip = fitz.Rect(0, part * HEIGHT / 4, WIDTH, (part + 1) * HEIGHT / 4)
        page.insert_image(clip, pixmap=source[0].get_pixmap(dpi=200, clip=clip))
    return out


def _scan_with_header() -> fitz.Document:
    """A scan on which a tool has stamped a native header line."""
    out = scan(_text(t.EN), dpi=200)
    out[0].insert_text((60, 40), t.HEADER, fontsize=9)
    return out


def _image_region() -> fitz.Document:
    """Native text with one paragraph that exists only as a picture."""
    source, out = _text([t.EN[1]]), fitz.open()
    page = _page(out)
    _box(page, (60, 70, 535, 140), _html([t.EN[0]]))
    clip = fitz.Rect(55, 65, 540, 125)
    page.insert_image(fitz.Rect(55, 150, 540, 210), pixmap=source[0].get_pixmap(dpi=200, clip=clip))
    _box(page, (60, 230, 535, 300), _html([t.EN[2]]))
    return out


def _chart_region() -> fitz.Document:
    source, out = fitz.open(), fitz.open()
    _draw_chart(_page(source))
    page = _page(out)
    clip = fitz.Rect(50, 70, 500, 365)
    page.insert_image(fitz.Rect(50, 70, 500, 365), pixmap=source[0].get_pixmap(dpi=200, clip=clip))
    page.insert_text((110, 385), t.CHART_CAPTION, fontsize=10)
    _box(page, (60, 430, 535, 600), _html([t.EN[1]]))
    return out


def _searchable_scan() -> fitz.Document:
    """A scan that already carries a good invisible text layer: OCR would be wasted."""
    out = scan(_text(t.EN), dpi=200)
    y = 80.0
    for paragraph in t.EN:
        words = paragraph.split()
        for start in range(0, len(words), 12):
            out[0].insert_text(
                (60, y), " ".join(words[start : start + 12]), fontsize=9, render_mode=3
            )
            y += 14
    return out


def _broken(shift: Callable[[int], int]) -> fitz.Document:
    """Looks right on screen, but the font maps its glyphs to wrong characters."""
    doc = fitz.open("pdf", _text(t.EN).tobytes())
    for xref in range(1, doc.xref_length()):
        kind, value = doc.xref_get_key(xref, "ToUnicode")
        if kind != "xref":
            continue
        cmap = int(value.split()[0])
        data = doc.xref_stream(cmap).decode("latin-1")
        head, separator, tail = data.partition("beginbf")
        changed = re.sub(
            r"<([0-9A-Fa-f]{4})>(\s*(?:\n|\]|$))",
            lambda m: f"<{shift(int(m[1], 16)):04X}>{m[2]}",
            tail,
        )
        doc.update_stream(cmap, (head + separator + changed).encode("latin-1"))
    return fitz.open("pdf", doc.tobytes())


def _join(*parts: list[str]) -> str:
    return "\n".join(paragraph for part in parts for paragraph in part)


def cases() -> list[tuple[Case, Builder]]:
    en = _join(t.EN)
    split = [[t.SPLIT_HEAD, *t.SPLIT_ROWS[:14]], [t.SPLIT_HEAD, *t.SPLIT_ROWS[14:]]]
    labels = list(t.CHART_LABELS)
    return [
        (Case("clean_en", "text", text=en), lambda: scan(_text(t.EN))),
        (Case("clean_serif", "text", text=en), lambda: scan(_text(t.EN, css="serif"))),
        (Case("small_print", "text", text=en), lambda: scan(_text(t.EN, css="small"))),
        (Case("low_resolution", "text", text=en), lambda: scan(_text(t.EN), dpi=100)),
        (Case("skewed_3deg", "text", text=en), lambda: scan(_text(t.EN), angle=3)),
        (Case("rotated_90", "text", text=en), lambda: scan(_text(t.EN), angle=90)),
        (Case("rotated_180", "text", text=en), lambda: scan(_text(t.EN), angle=180)),
        (Case("noisy", "text", text=en), lambda: scan(_text(t.EN), noise=28)),
        (
            Case("two_columns", "text", text=_join(t.COLUMN_LEFT, t.COLUMN_RIGHT)),
            lambda: scan(_columns()),
        ),
        (Case("german", "language", text=_join(t.DE)), lambda: scan(_text(t.DE))),
        (Case("french", "language", text=_join(t.FR)), lambda: scan(_text(t.FR))),
        (Case("spanish", "language", text=_join(t.ES)), lambda: scan(_text(t.ES))),
        (Case("arabic", "language", text=_join(t.AR)), lambda: scan(_text(t.AR, rtl=True))),
        (Case("persian", "language", text=_join(t.FA)), lambda: scan(_text(t.FA, rtl=True))),
        (Case("native_text", "mixed", text=en), lambda: _text(t.EN)),
        (Case("searchable_scan", "mixed", text=en), _searchable_scan),
        (Case("scan_in_strips", "mixed", text=en), _striped_scan),
        (
            Case("scan_with_stamp", "mixed", text=_join([t.HEADER], t.EN)),
            _scan_with_header,
        ),
        (Case("image_paragraph", "mixed", text=en), _image_region),
        (Case("broken_private_use", "mixed", text=en), lambda: _broken(lambda c: 0xE000 + c)),
        (Case("broken_shifted", "mixed", text=en), lambda: _broken(lambda c: c + 3)),
        (Case("native_ruled", "table", tables=[t.TABLE]), lambda: _table(lines=True)),
        (Case("native_borderless", "table", tables=[t.TABLE]), lambda: _table(lines=False)),
        (Case("native_merged_header", "table", tables=[t.MERGED]), _merged),
        (Case("native_two_pages", "table", pages=2, tables=split), _split_table),
        (Case("scan_ruled", "table", tables=[t.TABLE]), lambda: scan(_table(lines=True))),
        (
            Case("scan_ruled_skewed", "table", tables=[t.TABLE]),
            lambda: scan(_table(lines=True), angle=2),
        ),
        (Case("scan_borderless", "table", tables=[t.TABLE]), lambda: scan(_table(lines=False))),
        (Case("scan_merged_header", "table", tables=[t.MERGED]), lambda: scan(_merged())),
        (
            Case("scan_two_pages", "table", pages=2, tables=split),
            lambda: scan(_split_table()),
        ),
        (Case("native_vector_chart", "chart", labels=labels), _chart),
        (Case("chart_image", "chart", labels=labels), _chart_region),
        (Case("scan_chart", "chart", labels=labels), lambda: scan(_chart())),
    ]


def build(directory: Path, chosen: list[tuple[Case, Builder]]) -> list[tuple[Case, Path]]:
    directory.mkdir(parents=True, exist_ok=True)
    result = []
    for case, builder in chosen:
        path = directory / f"{case.name}.pdf"
        builder().save(path, garbage=3, deflate=True)
        result.append((case, path))
    return result
