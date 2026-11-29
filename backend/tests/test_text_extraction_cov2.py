"""Remaining text-extraction paths: failing pages, native PDF pages, empty DOCX blocks."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import fitz
import pytest
from docx import Document as DocxDocument

from app.domains.documents.services import text_extraction as te


def _pdf(pages: list[str]) -> bytes:
    document = fitz.open()
    for text in pages:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
    payload = document.tobytes()
    document.close()
    return payload


class _BrokenPage:
    def get_text(self, mode: str) -> str:
        raise RuntimeError("corrupt page stream")


class _FakeDoc:
    page_count = 2

    def __init__(self) -> None:
        self.closed = False

    def __getitem__(self, index: int) -> Any:
        if index == 0:
            return SimpleNamespacePage("first")
        return _BrokenPage()

    def close(self) -> None:
        self.closed = True


class SimpleNamespacePage:
    def __init__(self, text: str) -> None:
        self._text = text

    def get_text(self, mode: str) -> str:
        return f" {self._text} "


def test_pdf_page_failure_names_the_page_and_closes_the_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = _FakeDoc()
    monkeypatch.setattr(te, "open_pdf", lambda source: document)

    iterator = te.iter_pdf_sections(b"ignored")
    first = next(iterator)
    assert (first.page_number, first.text) == (1, "first")
    with pytest.raises(ValueError, match="failed to extract text from pdf page 2") as info:
        next(iterator)
    assert isinstance(info.value.__cause__, RuntimeError)
    assert document.closed is True


def test_native_pdf_pages_keep_empty_scanned_pages(tmp_path: Path) -> None:
    content = _pdf(["Text page", ""])
    sections = te.extract_pdf_pages_native(content)
    assert [(s.page_number, s.text) for s in sections] == [(1, "Text page"), (2, "")]
    assert sections[1].char_count == 0

    path = tmp_path / "doc.pdf"
    path.write_bytes(content)
    assert [s.text for s in te.extract_pdf_pages_native(path)] == ["Text page", ""]
    assert te._extract_pdf_sections(path) == te.extract_pdf_pages_native(path)


def test_txt_helper_returns_a_list_from_bytes_and_paths(tmp_path: Path) -> None:
    assert [s.text for s in te._extract_txt_sections(b"  hello  ")] == ["hello"]
    path = tmp_path / "a.txt"
    path.write_text("from disk", encoding="utf-8")
    sections = te._extract_txt_sections(path)
    assert [(s.page_number, s.text) for s in sections] == [(1, "from disk")]


def test_docx_skips_blank_paragraphs_and_numbers_the_rest() -> None:
    doc = DocxDocument()
    doc.add_paragraph("First")
    doc.add_paragraph("   ")
    doc.add_paragraph("")
    doc.add_paragraph("Second")
    buffer = BytesIO()
    doc.save(buffer)

    sections = te.extract_text_sections(file_type=" DOCX ", content=buffer.getvalue())

    assert [(s.page_number, s.text) for s in sections] == [(1, "First"), (2, "Second")]


def test_unsupported_file_type_is_rejected_when_iterated() -> None:
    with pytest.raises(ValueError, match="unsupported file type: exe"):
        te.extract_text_sections(file_type="exe", content=b"MZ")
