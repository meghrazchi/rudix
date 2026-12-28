"""Seconds per page of the text steps on pages as full as real ones.

The pages of the parity corpus hold a few lines each, which hides costs that grow with the
number of characters on a page.
"""

from __future__ import annotations

import random
import tempfile
import time
from pathlib import Path
from statistics import median

import fitz  # type: ignore[import-untyped]

from app.domains.documents.extraction.pdf_engine import PdfExtractionStream
from scripts.ingest_accuracy import draw
from scripts.ingest_accuracy.pdf_cases import (
    LIABILITY,
    PART_HEADER,
    RETURNS,
    WARRANTY,
)
from scripts.ingest_accuracy.runner import ingest

PAGES = 40


def _text_pages(*, header_line: bool) -> bytes:
    doc = fitz.open()
    pick = random.Random(3)
    for number in range(1, PAGES + 1):
        page = draw.new_page(doc)
        if header_line:
            page.insert_text((70, 40), "Annual report", fontsize=9)
            page.draw_line((70, 46), (525, 46))
        y = draw.heading(page, 75, f"Section {number}")
        for _ in range(9):
            bodies = pick.sample([WARRANTY, RETURNS, LIABILITY], 2)
            y = draw.paragraph(page, y, f"Item {pick.randint(1000, 9999)}. {' '.join(bodies)}")
    return draw.finish(doc)


def _table_pages() -> bytes:
    doc = fitz.open()
    pick = random.Random(4)
    for number in range(1, PAGES + 1):
        page = draw.new_page(doc)
        y = draw.paragraph(page, draw.heading(page, 75, f"Table {number}"), RETURNS)
        rows = [PART_HEADER]
        for part in range(25):
            code, stock, price = (pick.randint(1, 9999) for _ in range(3))
            rows.append([f"P-{code}", f"Bearing {part}", str(stock), f"{price / 100:.2f}"])
        draw.table(page, y, rows, [70, 160, 320, 400, 480])
    return draw.finish(doc)


def measure_speed(repeats: int) -> None:
    """Median milliseconds per page: extraction in one process, then all text steps."""
    kinds = {
        "text": _text_pages(header_line=False),
        "text_header_line": _text_pages(header_line=True),
        "tables": _table_pages(),
    }
    with tempfile.TemporaryDirectory() as folder:
        for name, data in kinds.items():
            path = Path(folder) / f"{name}.pdf"
            path.write_bytes(data)
            extract, everything = [], []
            for _ in range(repeats):
                started = time.perf_counter()
                with PdfExtractionStream(path, aligned_tables=True) as stream:
                    list(stream.pages())
                extract.append(time.perf_counter() - started)
                everything.append(sum(ingest(path, "pdf")[1].values()))
            values = [median(times) * 1000 / PAGES for times in (extract, everything)]
            print(f"{name:18} extraction {values[0]:6.1f} ms/page, to chunks {values[1]:6.1f}")
