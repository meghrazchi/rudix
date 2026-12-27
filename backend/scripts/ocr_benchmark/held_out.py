"""A second set of pages, written after the recognizer was tuned on ``corpus.cases``.

Its layouts, texts, and defects differ from the first set, so its numbers show how well the
rules carry over. Do not tune thresholds on it; add a new case to the first set instead.
"""

from __future__ import annotations

import random

import fitz  # type: ignore[import-untyped]
import numpy as np

from scripts.ocr_benchmark.corpus import (
    HEIGHT,
    WIDTH,
    Builder,
    Case,
    _box,
    _html,
    _join,
    _page,
    _text,
    scan,
)

_SUBJECTS = (
    "The committee|Our laboratory|A second audit|The harbour office|Each supplier|The museum"
)
_VERBS = "approved|measured|questioned|published|repeated|compared"
_OBJECTS = (
    "the revised budget|nineteen samples|a detailed forecast|the storage contract|old drawings"
)
_ENDS = (
    "before the end of March|in 47 of 60 cases|without further comment|for the third time|"
    "at a cost of 8,340 dollars|under section 12.4"
)
DE = [
    "Der Verein übernimmt die Kosten für Übungsleiter, sofern der Antrag bis zum 15. März "
    "eingegangen ist. Spätere Anträge werden nicht berücksichtigt.",
    "Für größere Räume gelten die Gebühren gemäß Anhang B; Schüler zahlen die Hälfte.",
]
FA = [
    "کتابخانه مرکزی هر روز از ساعت هشت صبح تا شش عصر باز است و کتاب ها را برای دو هفته امانت می دهد.",
    "برای تمدید زمان امانت باید پیش از پایان مهلت با کارمند بخش گردش کتاب تماس گرفت.",
]
WIDE = [
    ["Quarter", "Sales", "Costs", "Margin", "Staff", "Share"],
    ["Q1 2023", "14,210", "11,034", "22.4%", "118", "0.31"],
    ["Q2 2023", "15,875", "11,960", "24.7%", "121", "0.33"],
    ["Q3 2023", "13,402", "10,877", "18.8%", "119", "0.29"],
    ["Q4 2023", "17,990", "13,105", "27.2%", "126", "0.36"],
]
BOOK = [
    ["Sample", "Temperature", "Yield"],
    ["Alpha", "21.5", "0.83"],
    ["Beta", "24.0", "0.79"],
    ["Gamma", "26.5", "0.91"],
    ["Delta", "29.0", "0.64"],
]
CELLS = [
    ["Task", "Owner", "Notes"],
    ["Inspect roof", "Miller", "Check the gutters and the north side first"],
    ["Paint hall", "Sanders", "Two coats, colour as in the entrance"],
    ["Order chairs", "Brown", "Ask for the price of 40 pieces"],
]
AR_TABLE = [["المدينة", "السكان", "المساحة"], ["القاهرة", "950", "606"], ["دمشق", "210", "105"],
            ["بغداد", "720", "204"]]  # fmt: skip
CHART = ["Mean delay per month", "Minutes", "Rail", "Bus", "Jan", "Feb", "Mar", "Apr", "May",
         "2.5", "5.0", "7.5", "10.0"]  # fmt: skip
PIE = ["Budget by department", "Research 45%", "Sales 30%", "Support 25%"]


def _sentences(seed: int, count: int) -> str:
    pick = random.Random(seed)
    parts = [part.split("|") for part in (_SUBJECTS, _VERBS, _OBJECTS, _ENDS)]
    return " ".join(" ".join(pick.choice(part) for part in parts) + "." for _ in range(count))


DENSE = [_sentences(seed, 7) for seed in range(9)]
COLUMNS = [_sentences(40 + seed, 9) for seed in range(3)]
TITLE = "Annual review of the regional transport and storage programme for the coming years"


def _three_columns() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    _box(page, (45, 50, 550, 80), f"<p><b>{TITLE}</b></p>")
    for index, text in enumerate(COLUMNS):
        left = 45 + index * 172
        _box(page, (left, 95, left + 155, 700), _html([text]))
    return doc


def _persian_columns() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    _box(page, (310, 70, 545, 400), _html([FA[0], FA[1]], rtl=True))
    _box(page, (50, 70, 285, 400), _html([FA[1], FA[0]], rtl=True))
    return doc


def _right_aligned() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    _box(page, (60, 60, 535, 130), _html([DENSE[0][:150]]))
    for r, row in enumerate(WIDE):
        for c, text in enumerate(row):
            right = 130 + c * 80
            x = 70 if c == 0 else right - fitz.get_text_length(text, "helv", 9.5)
            page.insert_text((x, 160 + r * 17), text, fontsize=9.5)
    return doc


def _booktabs() -> fitz.Document:
    """Three horizontal rules and no vertical one, as in papers; centred columns."""
    doc = fitz.open()
    page = _page(doc)
    for y, width in ((100, 1.2), (122, 0.6), (122 + 18 * 4 + 6, 1.2)):
        page.draw_line((120, y), (470, y), width=width)
    for r, row in enumerate(BOOK):
        for c, text in enumerate(row):
            length = fitz.get_text_length(text, "tiro", 11)
            y = 115 + r * 18 + (4 if r else 0)
            page.insert_text((180 + c * 115 - length / 2, y), text, fontsize=11, fontname="tiro")
    return doc


def _long_cells(rows: list[list[str]], *, rtl: bool = False) -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    edges = [70, 180, 270, 420]
    for r in range(len(rows) + 1):
        page.draw_line((edges[0], 90 + r * 40), (edges[-1], 90 + r * 40), width=0.7)
    for x in edges:
        page.draw_line((x, 90), (x, 90 + len(rows) * 40), width=0.7)
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            column = len(row) - 1 - c if rtl else c
            cell = (edges[column] + 4, 93 + r * 40, edges[column + 1] - 4, 129 + r * 40)
            _box(page, cell, _html([text], rtl=rtl))
    return doc


def _line_chart() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    page.insert_text((190, 100), CHART[0], fontsize=12)
    page.draw_rect((120, 130, 470, 330), width=0.8)
    for index, tick in enumerate(("0.0", "2.5", "5.0", "7.5", "10.0")):
        page.insert_text((95, 333 - index * 50), tick, fontsize=9)
    page.insert_text((80, 260), CHART[1], fontsize=10, rotate=90)
    for index, month in enumerate(CHART[4:9]):
        page.insert_text((140 + index * 72, 346), month, fontsize=9)
    for points, colour in (
        ((60, 90, 40, 110, 80), (0.8, 0.1, 0.1)),
        ((20, 50, 70, 60, 130), (0.1, 0.4, 0.1)),
    ):
        path = [fitz.Point(148 + i * 72, 320 - value) for i, value in enumerate(points)]
        page.draw_polyline(path, color=colour, width=1.5)
    for index, name in enumerate(CHART[2:4]):
        page.insert_text((490, 160 + index * 16), name, fontsize=10)
    return doc


def _pie() -> fitz.Document:
    doc = fitz.open()
    page = _page(doc)
    page.insert_text((210, 100), PIE[0], fontsize=13)
    page.draw_circle((290, 250), 90, fill=(0.6, 0.7, 0.9), width=1)
    for angle in ((290, 160), (212, 295), (368, 295)):
        page.draw_line((290, 250), angle)
    for text, point in zip(PIE[1:], ((400, 200), (260, 365), (110, 200)), strict=True):
        page.insert_text(point, text, fontsize=11)
    return doc


def _photo() -> fitz.Document:
    """A picture without any text: nothing may be added to the page."""
    doc = _text(DE)
    rng = np.random.default_rng(5)
    small = rng.integers(0, 255, (24, 32), dtype=np.uint8)
    pixels = np.kron(small, np.ones((16, 16), dtype=np.uint8))
    smooth = pixels.astype(float)
    for _ in range(12):
        smooth = (smooth + np.roll(smooth, 3, 0) + np.roll(smooth, 3, 1)) / 3
    data = smooth.astype(np.uint8)
    picture = fitz.Pixmap(fitz.csGRAY, data.shape[1], data.shape[0], data.tobytes(), False)
    doc[0].insert_image(fitz.Rect(150, 300, 450, 525), pixmap=picture)
    return doc


def _degraded(source: fitz.Document, *, dpi: int, mode: str) -> fitz.Document:
    pixmap = source[0].get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
    rows = np.frombuffer(pixmap.samples, np.uint8).reshape(pixmap.height, pixmap.stride)
    grey = rows[:, : pixmap.width].astype(float)
    if mode == "shadow":
        grey *= 1 - 0.6 * np.linspace(0, 1, pixmap.width)[None, :]
    elif mode == "reversed":
        grey = 255 - grey
    elif mode == "blurred":
        for axis in (0, 1, 0, 1):
            grey = (np.roll(grey, 1, axis) + grey + np.roll(grey, -1, axis)) / 3
    else:
        grey = grey * 0.7 + 40 + np.random.default_rng(11).normal(0, 55, grey.shape)
    data = np.clip(grey, 0, 255).astype(np.uint8).tobytes()
    image = fitz.Pixmap(fitz.csGRAY, pixmap.width, pixmap.height, data, False)
    out = fitz.open()
    page = out.new_page(width=WIDTH, height=HEIGHT)
    page.insert_image(page.rect, stream=image.tobytes("jpeg", jpg_quality=60))
    return out


def held_out() -> list[tuple[Case, Builder]]:
    dense, german, persian = _join(DENSE), _join(DE), _join([FA[0], FA[1], FA[1], FA[0]])
    return [
        (Case("dense_page", "text", text=dense), lambda: scan(_text(DENSE, css="serif"), dpi=150)),
        (
            Case("dense_skew_noise", "text", text=dense),
            lambda: scan(_text(DENSE), dpi=150, angle=-4.5, noise=15),
        ),
        (Case("rotated_270_german", "text", text=german), lambda: scan(_text(DE), angle=270)),
        (
            Case("three_columns", "text", text=_join([TITLE], COLUMNS)),
            lambda: scan(_three_columns()),
        ),
        (Case("persian_columns", "text", text=persian), lambda: scan(_persian_columns())),
        (Case("shadow", "text", text=dense), lambda: _degraded(_text(DENSE), dpi=150, mode="shadow")),
        (
            Case("reversed", "text", text=german),
            lambda: _degraded(_text(DE), dpi=150, mode="reversed"),
        ),
        (
            Case("blurred_100dpi", "text", text=dense),
            lambda: _degraded(_text(DENSE), dpi=100, mode="blurred"),
        ),
        (Case("strong_noise", "text", text=german), lambda: _degraded(_text(DE), dpi=200, mode="n")),
        (Case("photo_without_text", "mixed", text=german), _photo),
        (Case("native_right_aligned", "table", tables=[WIDE]), _right_aligned),
        (Case("scan_right_aligned", "table", tables=[WIDE]), lambda: scan(_right_aligned())),
        (Case("native_booktabs", "table", tables=[BOOK]), _booktabs),
        (Case("scan_booktabs", "table", tables=[BOOK]), lambda: scan(_booktabs(), angle=1.2)),
        (Case("native_long_cells", "table", tables=[CELLS]), lambda: _long_cells(CELLS)),
        (Case("scan_long_cells", "table", tables=[CELLS]), lambda: scan(_long_cells(CELLS))),
        (
            Case("scan_arabic_table", "table", tables=[AR_TABLE]),
            lambda: scan(_long_cells(AR_TABLE, rtl=True)),
        ),
        (Case("native_line_chart", "chart", labels=CHART), _line_chart),
        (Case("scan_line_chart", "chart", labels=CHART), lambda: scan(_line_chart(), dpi=150)),
        (Case("scan_pie_chart", "chart", labels=PIE), lambda: scan(_pie())),
    ]  # fmt: skip
