"""A third set of pages, written after the defects found by ``held_out`` were repaired.

``held_out`` stopped being unseen with those repairs; these pages were not used for any
decision before their first run.
"""

from __future__ import annotations

import fitz  # type: ignore[import-untyped]

from scripts.ocr_benchmark import texts as t
from scripts.ocr_benchmark.corpus import Builder, Case, _box, _html, _join, _page, _text, scan
from scripts.ocr_benchmark.held_out import _degraded, _sentences

NEWS = [_sentences(200 + seed, 5) for seed in range(5)]
CONTENTS = [
    ("1 Scope of the agreement", "3"),
    ("2 Delivery and acceptance", "5"),
    ("3 Prices and payment", "9"),
    ("4 Warranty", "14"),
    ("5 Termination", "17"),
]
INVOICE = [
    ["Pos.", "Description", "Qty", "Unit price", "Total"],
    ["1", "Steel bracket, large", "12", "4.80", "57.60"],
    ["2", "Hinge", "40", "1.25", "50.00"],
    ["3", "Mounting kit for doors", "6", "18.90", "113.40"],
    ["4", "Delivery", "1", "25.00", "25.00"],
]
PERSIAN = [["شهر", "جمعیت", "مساحت"], ["شیراز", "870", "240"], ["تبریز", "640", "324"],
           ["اصفهان", "920", "551"]]  # fmt: skip
BARS = ["Energy mix", "Share in percent", "Wind", "Solar", "Coal", "2021", "2022", "2023",
        "38", "44", "51"]  # fmt: skip


def _contents() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    page.insert_text((70, 90), "Contents", fontsize=15)
    for index, (title, number) in enumerate(CONTENTS):
        page.insert_text((70, 125 + index * 20), title, fontsize=11)
        page.insert_text((500, 125 + index * 20), number, fontsize=11)
    return doc


def _invoice() -> fitz.Document:
    """Shaded header row, no vertical lines, totals aligned to the right."""
    doc = fitz.open()
    page = _page(doc)
    _box(page, (60, 50, 535, 110), _html([NEWS[0][:160]]))
    page.draw_rect((60, 130, 535, 150), fill=(0.85, 0.85, 0.85), color=None)
    lefts, rights = (65, 105), (330, 430, 530)
    for r, row in enumerate(INVOICE):
        y = 144 + r * 20
        for x, text in zip(lefts, row[:2], strict=True):
            page.insert_text((x, y), text, fontsize=10)
        for x, text in zip(rights, row[2:], strict=True):
            page.insert_text((x - fitz.get_text_length(text, "helv", 10), y), text, fontsize=10)
    return doc


def _persian_table() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    edges = [90, 210, 330, 450]
    for r in range(5):
        page.draw_line((90, 100 + r * 30), (450, 100 + r * 30), width=1)
    for x in edges:
        page.draw_line((x, 100), (x, 220), width=1)
    for r, row in enumerate(PERSIAN):
        for c, text in enumerate(row):
            cell = (edges[2 - c] + 6, 106 + r * 30, edges[3 - c] - 6, 128 + r * 30)
            _box(page, cell, _html([text], rtl=True))
    return doc


def _bars() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    _box(page, (60, 50, 535, 130), _html([NEWS[1][:200]]))
    page.insert_text((230, 170), BARS[0], fontsize=13)
    page.insert_text((95, 350), BARS[1], fontsize=10, rotate=90)
    page.draw_line((120, 400), (440, 400), width=1)
    page.draw_line((120, 190), (120, 400), width=1)
    shades = ((0.2, 0.4, 0.7), (0.95, 0.8, 0.3), (0.5, 0.5, 0.5))
    for index, year in enumerate(BARS[5:8]):
        left, base = 150 + index * 95, 400.0
        for share, shade in zip((60 + index * 15, 50, 30), shades, strict=True):
            page.draw_rect((left, base - share, left + 45, base), fill=shade, width=0.4)
            base -= share
        page.insert_text((left + 14, base - 5), BARS[8 + index], fontsize=10)
        page.insert_text((left + 10, 415), year, fontsize=10)
    for index, name in enumerate(BARS[2:5]):
        page.draw_rect((460, 200 + index * 18, 470, 210 + index * 18), fill=shades[index])
        page.insert_text((476, 209 + index * 18), name, fontsize=10)
    return doc


def final_check() -> list[tuple[Case, Builder]]:
    news, french = _join(NEWS), _join(t.FR)
    contents = "Contents " + " ".join(f"{title} {number}" for title, number in CONTENTS)
    return [
        (Case("noise_25", "text", text=news), lambda: scan(_text(NEWS), dpi=200, angle=2, noise=25)),
        (Case("noise_40", "text", text=news), lambda: scan(_text(NEWS), dpi=300, noise=40)),
        (Case("low_dpi_noise", "text", text=news), lambda: scan(_text(NEWS), dpi=120, noise=12)),
        (Case("blurred", "text", text=news), lambda: _degraded(_text(NEWS), dpi=130, mode="blurred")),
        (Case("french_serif", "text", text=french), lambda: scan(_text(t.FR, css="serif"), angle=-5)),
        (Case("french_shadow", "text", text=french), lambda: _degraded(_text(t.FR), dpi=200, mode="shadow")),
        (Case("persian_skewed", "text", text=_join(t.FA)), lambda: scan(_text(t.FA, rtl=True), angle=2.5)),
        (Case("arabic_upside_down", "text", text=_join(t.AR)), lambda: scan(_text(t.AR, rtl=True), angle=180)),
        (Case("native_contents", "text", text=contents), _contents),
        (Case("scan_contents", "text", text=contents), lambda: scan(_contents())),
        (Case("native_invoice", "table", tables=[INVOICE]), _invoice),
        (Case("scan_invoice", "table", tables=[INVOICE]), lambda: scan(_invoice())),
        (Case("scan_invoice_poor", "table", tables=[INVOICE]), lambda: scan(_invoice(), dpi=130, angle=1.5, noise=15)),
        (Case("scan_invoice_sideways", "table", tables=[INVOICE]), lambda: scan(_invoice(), angle=90)),
        (Case("scan_persian_table", "table", tables=[PERSIAN]), lambda: scan(_persian_table())),
        (Case("native_stacked_bars", "chart", labels=BARS), _bars),
        (Case("scan_stacked_bars", "chart", labels=BARS), lambda: scan(_bars())),
        (Case("poor_stacked_bars", "chart", labels=BARS), lambda: scan(_bars(), dpi=130, noise=15)),
    ]  # fmt: skip
