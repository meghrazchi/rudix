"""From a scanned page to the marked place of a citation: OCR, chunking, and preview agree.

Each part has its own tests with prepared input. This one hands the real output of each step to
the next: OCR blocks, the structured chunker, the stored JSON, and the reader of the preview.
"""

from __future__ import annotations

import json
from uuid import UUID

import fitz  # type: ignore[import-untyped]
import pytest

from app.domains.documents.chunking.strategies.structured import StructuredStrategy
from app.domains.documents.ocr import recognizer
from app.domains.documents.ocr import tesseract_cli as cli
from app.domains.documents.ocr.page_reader import WordLevelReader
from app.domains.documents.services.ocr_service import OcrJob
from app.domains.documents.services.source_regions import locate_quote, parse_regions
from app.workers.ingestion.pages import to_chunk_pages

WIDTH, HEIGHT = 400.0, 600.0
LINES = [
    f"Item {number} of the report is kept by the office for {number + 2} years."
    for number in range(20)
]


def _scan() -> fitz.Document:
    document = fitz.open()
    page = document.new_page(width=WIDTH, height=HEIGHT)
    for index, text in enumerate(LINES):
        page.insert_text((40, 60 + 24 * index), text)
    return document


@pytest.mark.asyncio
async def test_the_boxes_of_a_chunk_cover_exactly_its_lines_on_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = _scan()
    printed = document[0].get_text("words")
    # Words come in reading order; every line starts with "Item".
    line_tops = [word[1] / HEIGHT for word in printed if word[4] == "Item"]

    def recognize(_: object, *, dpi: float, mode: int, **__: object) -> list[cli.Word]:
        if mode != cli.AUTO:  # a second look at a small piece: nothing new
            return []
        scale = dpi / 72
        return [
            cli.Word(text, (x0 * scale, y0 * scale, x1 * scale, y1 * scale), 0.95, (block, line))
            for x0, y0, x1, y1, text, block, line, _ in printed
        ]

    # The stand-in does not look at the picture, so the page must not be turned.
    monkeypatch.setattr(recognizer, "find_rotation", lambda *_, **__: 0.0)
    monkeypatch.setattr(cli, "recognize", recognize)
    monkeypatch.setattr(cli, "detect_orientation", lambda *_, **__: None)
    monkeypatch.setattr(cli, "installed_languages", lambda: frozenset({"eng"}))

    read = WordLevelReader(document, OcrJob(languages=["eng"], dpi=200, recognizer="tesseract"))(1)
    record = {
        "page_number": 1,
        "text": read.text,
        "char_count": len(read.text),
        "blocks": read.blocks,
    }
    strategy = StructuredStrategy(
        chunk_size_tokens=60,
        chunk_overlap_tokens=0,
        embedding_model="text-embedding-3-small",
        index_version="v1",
        file_type="pdf",
    )
    chunks = await strategy.chunk(document_id=UUID(int=1), pages=to_chunk_pages([record]))
    assert len(chunks) > 2

    for chunk in chunks:
        (region,) = parse_regions(json.loads(json.dumps(chunk.source_regions)))
        inside = [index for index, line in enumerate(LINES) if line in chunk.text]
        tops = sorted(box[1] for box in region.boxes)
        assert tops == pytest.approx([line_tops[index] for index in inside], abs=0.002)
        quote = next(line for line in LINES if line in chunk.text)
        start = chunk.text.index(quote)
        (span,) = locate_quote(
            [(1, read.text)],
            chunk_text=chunk.text,
            start=start,
            end=start + len(quote),
            page_hint=1,
            regions=[region],
        )
        assert read.text[span.start : span.end] == quote
