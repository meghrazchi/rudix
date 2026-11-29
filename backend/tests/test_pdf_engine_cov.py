from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fitz
import pytest

from app.domains.documents.extraction import pdf_engine
from app.domains.documents.extraction.models import (
    BoundingBox,
    DocumentProfile,
    ExtractionResult,
    ImageBlock,
    PageExtractionResult,
    TableBlock,
    TableCell,
    TextBlock,
    page_to_section,
)
from app.domains.documents.extraction.pdf_engine import PdfExtractionStream, extract_pdf


def _pdf_bytes(texts: list[str]) -> bytes:
    doc = fitz.open()
    for text in texts:
        page = doc.new_page()
        page.insert_text((72, 100), text)
    data = doc.tobytes()
    doc.close()
    return data


def test_stream_from_path_and_max_pages(tmp_path: Path) -> None:
    path = tmp_path / "a.pdf"
    path.write_bytes(_pdf_bytes(["alpha " * 20, "beta " * 20, "gamma " * 20]))
    with PdfExtractionStream(path, max_pages=2) as stream:
        pages = list(stream.pages())
        result = stream.result()
    assert [p.page_number for p in pages] == [1, 2]
    assert result.page_count == 3
    assert any("Only 2 of 3 pages extracted" in w for w in result.warnings)
    assert result.pages == []
    assert result.extraction_confidence == 1.0


def test_malformed_pdf_raises_value_error() -> None:
    with pytest.raises(ValueError, match="malformed or corrupted PDF"):
        PdfExtractionStream(b"not a pdf at all")


def test_encrypted_pdf_stream_and_extract() -> None:
    doc = fitz.open()
    doc.new_page().insert_text((72, 100), "secret text " * 5)
    data = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="user", owner_pw="owner")
    doc.close()
    with PdfExtractionStream(data) as stream:
        assert stream.early_profile == DocumentProfile.encrypted
        assert list(stream.pages()) == []
        res = stream.result()
    assert res.is_encrypted and res.extraction_confidence == 0.0
    assert "password-protected" in res.warnings[0]
    full = extract_pdf(data)
    assert full.is_encrypted and full.pages == []


def test_extract_pdf_whole_document_and_no_early_profile() -> None:
    data = _pdf_bytes(["hello world " * 10])
    with PdfExtractionStream(data) as stream:
        assert stream.early_profile is None
    result = extract_pdf(data, enable_table_extraction=False, enable_image_extraction=False)
    assert len(result.pages) == 1
    assert result.page_summaries is None
    assert "hello world" in result.pages[0].text_blocks[0].text


def test_page_failure_becomes_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("bad page")

    monkeypatch.setattr(pdf_engine, "_extract_page", boom)
    result = extract_pdf(_pdf_bytes(["x"]))
    assert result.pages[0].char_count == 0
    assert result.pages[0].requires_ocr is True
    assert "Page 1 extraction failed: bad page" in result.warnings


def test_empty_summaries_confidence_zero() -> None:
    with PdfExtractionStream(_pdf_bytes(["x"])) as stream:
        assert stream.result().extraction_confidence == 0.0


def test_text_blocks_of_skips_images_and_keeps_text() -> None:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Line one")
    pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 20, 20), False)
    pix.clear_with(200)
    page.insert_image(fitz.Rect(100, 200, 200, 300), pixmap=pix)
    blocks = pdf_engine.text_blocks_of(page)
    assert len(blocks) == 1
    assert blocks[0][4] == "Line one\n"
    doc.close()


def test_extract_text_blocks_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = [
        (0, 0, 1, 1, "short"),  # too few fields
        (0, 0, 10, 10, "img", 0, 1),  # non-text type
        (0, 0, 10, 10, "   ", 0, 0),  # blank
        (0, 0, 10, 10, "covered", 0, 0),  # inside table
        (50, 50, 80, 60, " kept ", 1, 0),
    ]
    monkeypatch.setattr(pdf_engine, "text_blocks_of", lambda _p: raw)
    blocks, chars, area = pdf_engine._extract_text_blocks(
        SimpleNamespace(),  # type: ignore[arg-type]
        3,
        excluded_rects=[fitz.Rect(0, 0, 10, 10)],
    )
    assert [b.text for b in blocks] == ["kept"]
    assert blocks[0].page_number == 3 and chars == 4 and area == 300.0


class _Table:
    def __init__(self, rows: Any, bbox: tuple[float, float, float, float] = (0, 0, 10, 10)):
        self._rows = rows
        self.bbox = bbox

    def extract(self) -> Any:
        if isinstance(self._rows, Exception):
            raise self._rows
        return self._rows


def test_extract_tables_success_empty_and_failures() -> None:
    tables = [
        _Table([]),
        _Table([[], []]),
        _Table([["a", None], ["b", "c"]]),
        _Table(RuntimeError("explode")),
    ]
    page = SimpleNamespace(find_tables=lambda: SimpleNamespace(tables=tables))
    blocks, rects, warnings = pdf_engine._extract_tables(page, 2)  # type: ignore[arg-type]
    assert len(blocks) == 1 and len(rects) == 1
    assert blocks[0].markdown == "| a |  |\n| --- | --- |\n| b | c |"
    assert blocks[0].cells[1].text == ""
    assert warnings == ["Table 4 on page 2 failed: explode"]


def test_extract_tables_unavailable_and_generic_failure() -> None:
    def no_attr() -> Any:
        raise AttributeError("nope")

    def broken() -> Any:
        raise RuntimeError("kaput")

    _, _, w1 = pdf_engine._extract_tables(SimpleNamespace(find_tables=no_attr), 1)  # type: ignore[arg-type]
    assert "Table extraction unavailable on page 1" in w1[0]
    _, _, w2 = pdf_engine._extract_tables(SimpleNamespace(find_tables=broken), 4)  # type: ignore[arg-type]
    assert w2 == ["Table extraction failed on page 4: kaput"]


def test_extract_images_with_and_without_bbox() -> None:
    def bbox(info: Any) -> Any:
        if info == "good":
            return fitz.Rect(0, 0, 10, 10)
        if info == "empty":
            return fitz.Rect(0, 0, 0, 0)
        raise RuntimeError("no bbox")

    page = SimpleNamespace(get_images=lambda full: ["good", "empty", "err"], get_image_bbox=bbox)
    blocks, area = pdf_engine._extract_images(page, 5)  # type: ignore[arg-type]
    assert [b.confidence for b in blocks] == [0.95, 0.5, 0.5]
    assert blocks[0].bbox == BoundingBox(0, 0, 10, 10)
    assert area == 100.0

    def fail(full: bool) -> Any:
        raise RuntimeError("x")

    assert pdf_engine._extract_images(SimpleNamespace(get_images=fail), 1) == (  # type: ignore[arg-type]
        [],
        0.0,
    )


def test_rows_to_markdown_edge_cases() -> None:
    assert pdf_engine._rows_to_markdown([]) == ""
    assert pdf_engine._rows_to_markdown([[], []]) == ""


def test_is_substantially_covered_variants() -> None:
    zero = fitz.Rect(0, 0, 0, 0)
    assert pdf_engine._is_substantially_covered(zero, [fitz.Rect(0, 0, 5, 5)]) is False
    block = fitz.Rect(0, 0, 10, 10)
    assert pdf_engine._is_substantially_covered(block, [fitz.Rect(50, 50, 60, 60)]) is False
    assert pdf_engine._is_substantially_covered(block, [fitz.Rect(0, 0, 10, 2)]) is False
    assert pdf_engine._is_substantially_covered(block, [fitz.Rect(0, 0, 10, 8)]) is True


def test_extract_page_zero_size_rect() -> None:
    page = SimpleNamespace(rect=SimpleNamespace(width=0, height=0))
    page.get_text = lambda *a, **k: {"blocks": []}  # type: ignore[attr-defined]
    out = pdf_engine._extract_page(
        page,  # type: ignore[arg-type]
        page_number=1,
        min_chars_per_page=30,
        enable_table_extraction=False,
        enable_image_extraction=False,
    )
    assert out.text_coverage_ratio == 0.0 and out.requires_ocr is True


def test_text_blocks_of_dict_path_joins_spans() -> None:
    data = {
        "blocks": [
            {"type": 1, "bbox": (0, 0, 1, 1)},
            {
                "type": 0,
                "bbox": (1, 2, 3, 4),
                "lines": [
                    {"spans": [{"text": "ab"}, {"text": "cd"}]},
                    {"spans": [{"text": "ef\n"}]},
                ],
            },
        ]
    }
    page = SimpleNamespace(get_text=lambda *a, **k: data)
    assert pdf_engine.text_blocks_of(page) == [(1, 2, 3, 4, "abcd\nef\n", 1, 0)]  # type: ignore[arg-type]


def test_models_properties_and_sections() -> None:
    assert BoundingBox(0, 0, -1, 1).area == 0.0
    table = TableBlock(1, 0, 1, 1, (TableCell(0, 0, "x"),), "  ", (("x",),), None, 0.9, "e", None)
    img_plain = ImageBlock(1, "figure_chart", None, None, 0.5)
    img_cap = ImageBlock(1, "image", None, "A cap", 0.5)
    page = PageExtractionResult(
        page_number=1,
        text_blocks=[TextBlock(1, "  ", None, "text"), TextBlock(1, "Body", None, "text")],
        table_blocks=[table],
        image_blocks=[img_plain, img_cap],
        char_count=4,
        page_width=1,
        page_height=1,
        text_coverage_ratio=0.1,
        image_coverage_ratio=0.1,
        requires_ocr=False,
    )
    assert page.has_tables and page.has_images
    section = page_to_section(page)
    assert section.text == "Body\n\n[Figure Chart on page 1]\n\n[Image on page 1 — A cap]"
    result = ExtractionResult(DocumentProfile.encrypted, 1, [page], 1, 1, 2, [], "e", 0.123456, 3)
    assert result.to_sections()[0].page_number == 1
    snap = result.to_snapshot()
    assert snap["pages"][0]["text_block_count"] == 2
    assert snap["extraction_confidence"] == 0.1235


def test_summaries_prefers_stream_page_summaries() -> None:
    with PdfExtractionStream(_pdf_bytes(["word " * 20])) as stream:
        list(stream.pages())
        result = stream.result()
    assert result.page_summaries is not None
    assert result.summaries() is result.page_summaries
    assert result.to_snapshot()["pages"][0]["page_number"] == 1
