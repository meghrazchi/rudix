"""Prompts name a page only for files that have real pages."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.domains.chat.services.citation_service import CitationContextChunk, CitationService
from app.domains.chat.services.page_label import page_line, real_page
from app.domains.chat.services.prompt_service import (
    PromptContextChunk,
    _context_blocks,
    _lean_context_blocks,
)


@pytest.mark.parametrize(
    ("filename", "expected"),
    [("a.pdf", 37), ("A.PDF ", 37), ("a.docx", None), ("a.txt", None), ("a", None), ("", None)],
)
def test_only_pdf_files_have_pages(filename: str, expected: int | None) -> None:
    assert real_page(filename, 37) == expected
    assert page_line(filename, 37) == ("page_number=37\n" if expected else "")
    assert real_page(filename, None) is None


def test_source_headers_leave_out_a_paragraph_number() -> None:
    chunks = [
        PromptContextChunk(document_id="d", chunk_id=name, filename=name, page_number=37, text="t")
        for name in ("file.docx", "file.pdf")
    ]
    lean, classic = _lean_context_blocks(chunks, "b"), _context_blocks(chunks, "b")
    assert "[c1] file.docx\n" in lean and "[c2] file.pdf p.37\n" in lean
    assert classic.count("page_number=") == 1
    assert "filename=file.docx\nsimilarity_score" in classic


@pytest.mark.parametrize(("filename", "mismatches"), [("a.docx", 0), ("a.pdf", 1)])
def test_a_page_the_prompt_did_not_name_is_no_mismatch(filename: str, mismatches: int) -> None:
    chunk = CitationContextChunk(
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename=filename,
        page_number=37,
        text="The fee is 30 EUR.",
        similarity_score=0.8,
    )
    cited: Any = SimpleNamespace(
        chunk_id=str(chunk.chunk_id), filename=filename, page_number=1, text_snippet=chunk.text
    )
    result = CitationService().build_citations(
        not_found=False, answer="30 EUR", retrieved_chunks=[chunk], model_citations=[cited]
    )
    assert result.metadata_mismatch_count == mismatches
