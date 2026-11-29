"""Unit tests for ``ocr_service`` with a fake PyMuPDF document (no Tesseract needed)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.domains.documents.services import ocr_service
from app.domains.documents.services.ocr_service import (
    OcrDocumentResult,
    OcrPageResult,
    _char_density_confidence,
    merge_ocr_with_sections,
    run_ocr,
)
from app.domains.documents.services.text_extraction import ExtractedSection


class _FakePage:
    def __init__(self, text: str | Exception) -> None:
        self._text = text
        self.ocr_kwargs: dict[str, Any] = {}

    def get_textpage_ocr(self, **kwargs: Any) -> str:
        self.ocr_kwargs = kwargs
        if isinstance(self._text, Exception):
            raise self._text
        return "textpage"

    def get_text(self, *, textpage: str) -> str:
        assert textpage == "textpage"
        assert isinstance(self._text, str)
        return f"  {self._text}  "


class _FakeDoc:
    def __init__(self, pages: list[_FakePage]) -> None:
        self.pages = pages
        self.closed = False

    def __getitem__(self, index: int) -> _FakePage:
        return self.pages[index]

    def close(self) -> None:
        self.closed = True


def test_char_density_confidence_bands() -> None:
    assert _char_density_confidence("") == 0.0
    assert _char_density_confidence("   ") == 0.0
    assert _char_density_confidence("x" * 15) == pytest.approx(0.2)
    assert _char_density_confidence("x" * 30) == pytest.approx(0.4)
    assert _char_density_confidence("x" * 65) == pytest.approx(0.55)
    assert _char_density_confidence("x" * 100) == pytest.approx(0.8)
    assert _char_density_confidence("x" * 5000) == 1.0


def test_run_ocr_skips_when_no_candidate_pages() -> None:
    result = run_ocr(b"%PDF", [], languages="eng, deu")
    assert result.status == "skipped"
    assert result.pages == []
    assert result.duration_ms == 0
    assert result.languages == ["eng", "deu"]


@pytest.mark.parametrize("content_is_path", [False, True])
def test_run_ocr_reports_open_failure_for_every_page(
    monkeypatch: pytest.MonkeyPatch, content_is_path: bool
) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("corrupt pdf")

    monkeypatch.setattr(ocr_service.fitz, "open", boom)
    content: bytes | Path = Path("/tmp/x.pdf") if content_is_path else b"junk"
    result = run_ocr(content, [1, 2, 3], max_pages=2)
    assert result.status == "failed"
    assert [p.page_number for p in result.pages] == [1, 2]
    assert all(p.status == "failed" and p.confidence == 0.0 for p in result.pages)
    assert "PDF open failed: corrupt pdf" in (result.pages[0].warning or "")
    assert result.avg_confidence == 0.0


def test_run_ocr_mixed_pages_is_partial_and_passes_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = [_FakePage("a" * 120), _FakePage(RuntimeError("tess died")), _FakePage("b" * 10)]
    doc = _FakeDoc(pages)
    opened: dict[str, Any] = {}

    def fake_open(*args: Any, **kwargs: Any) -> _FakeDoc:
        opened.update(args=args, kwargs=kwargs)
        return doc

    monkeypatch.setattr(ocr_service.fitz, "open", fake_open)
    result = run_ocr(b"%PDF", [1, 2, 3], languages="eng+deu,fra", dpi=150)

    assert opened["kwargs"] == {"stream": b"%PDF", "filetype": "pdf"}
    assert pages[0].ocr_kwargs == {"language": "eng+deu+fra", "dpi": 150, "full": True}
    assert doc.closed
    assert result.status == "partial"
    assert result.languages == ["eng", "deu", "fra"]
    assert [p.status for p in result.pages] == ["completed", "failed", "completed"]
    assert result.pages[0].text == "a" * 120
    assert result.pages[1].warning == "OCR failed on page 2: tess died"
    assert result.pages[2].confidence == pytest.approx(0.133)
    assert result.avg_confidence == pytest.approx(
        (result.pages[0].confidence + 0.133) / 2, abs=1e-3
    )


def test_run_ocr_path_input_all_pages_fail_and_all_complete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failing = _FakeDoc([_FakePage(RuntimeError("x"))])
    monkeypatch.setattr(ocr_service.fitz, "open", lambda *a, **k: failing)
    result = run_ocr(Path("/tmp/x.pdf"), [1])
    assert result.status == "failed"
    assert result.avg_confidence is None
    assert failing.closed

    good = _FakeDoc([_FakePage("c" * 40)])
    monkeypatch.setattr(ocr_service.fitz, "open", lambda *a, **k: good)
    done = run_ocr(Path("/tmp/x.pdf"), [1])
    assert done.status == "completed"
    assert done.avg_confidence == pytest.approx(0.443)


def test_run_ocr_out_of_range_page_is_a_failed_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr_service.fitz, "open", lambda *a, **k: _FakeDoc([]))
    result = run_ocr(b"x", [1])
    assert result.status == "failed"
    assert "OCR failed on page 1" in (result.pages[0].warning or "")


def test_merge_ocr_replaces_only_sparse_pages_with_ocr_text() -> None:
    native = [
        ExtractedSection(page_number=1, text="short", char_count=5),
        ExtractedSection(page_number=2, text="n" * 50, char_count=50),
        ExtractedSection(page_number=3, text="tiny", char_count=4),
        ExtractedSection(page_number=4, text="", char_count=0),
    ]
    ocr = OcrDocumentResult(
        status="partial",
        pages=[
            OcrPageResult(1, "  recovered text  ", ["eng"], "completed"),
            OcrPageResult(2, "ignored", ["eng"], "completed"),
            OcrPageResult(3, "failed text", ["eng"], "failed"),
            OcrPageResult(4, "", ["eng"], "completed"),
        ],
        duration_ms=1,
        languages=["eng"],
    )
    merged = merge_ocr_with_sections(native, ocr)
    assert merged[0] == ExtractedSection(page_number=1, text="recovered text", char_count=14)
    assert merged[1] is native[1]
    assert merged[2] is native[2]
    assert merged[3] is native[3]
