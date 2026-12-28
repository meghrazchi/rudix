from __future__ import annotations

import codecs
from collections.abc import Iterator
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path
from typing import IO, Any

import fitz  # type: ignore[import-untyped]
from docx import Document as DocxDocument

# Extractors accept the content in memory or a path to it (R06-02, additive): workers pass
# the temporary file the stored object was streamed to, so PDF and TXT are never held in
# memory whole. DOCX (python-docx) still loads the whole file; the upload limit bounds it.
DocumentSource = bytes | Path


@dataclass(frozen=True)
class ExtractedSection:
    page_number: int
    text: str
    char_count: int
    # DOCX: the paragraph has a heading style (1 is the document title).
    heading_level: int | None = None


def _coerce_section(page_number: int, text: str) -> ExtractedSection:
    normalized_text = text.strip()
    return ExtractedSection(
        page_number=page_number,
        text=normalized_text,
        char_count=len(normalized_text),
    )


def open_pdf(source: DocumentSource) -> Any:
    """Open a PDF from bytes or from a path (pages are then loaded on demand)."""
    try:
        if isinstance(source, Path):
            return fitz.open(source)
        return fitz.open(stream=source, filetype="pdf")
    except Exception as exc:
        raise ValueError("malformed pdf file") from exc


def iter_pdf_sections(source: DocumentSource) -> Iterator[ExtractedSection]:
    """One section per page, produced page by page."""
    document = open_pdf(source)
    try:
        for page_index in range(document.page_count):
            try:
                text = document[page_index].get_text("text")
            except Exception as exc:
                raise ValueError(f"failed to extract text from pdf page {page_index + 1}") from exc
            yield _coerce_section(page_index + 1, text)
    finally:
        document.close()


def _extract_pdf_sections(content: DocumentSource) -> list[ExtractedSection]:
    return list(iter_pdf_sections(content))


def _cut_position(buffer: str, limit: int) -> int:
    """End of the next segment: after the last newline (else space) in the window."""
    for separator in ("\n", " "):
        position = buffer.rfind(separator, 0, limit)
        if position >= limit // 2:
            return position + 1
    return limit


def _open_binary(source: DocumentSource) -> IO[bytes]:
    return source.open("rb") if isinstance(source, Path) else BytesIO(source)


def iter_txt_sections(
    source: DocumentSource, *, segment_chars: int | None = None
) -> Iterator[ExtractedSection]:
    """Decode text in segments of at most ``INGEST_TEXT_SEGMENT_CHARS`` characters.

    The start of the file decides the encoding; bytes that do not fit are replaced. A text
    shorter than one segment is one section (page 1); a longer one becomes page-like
    sections 1..n cut at line (else word) boundaries.
    """
    from app.core.config import settings  # lazy: this module imports without settings
    from app.domains.documents.extraction.text_encoding import SAMPLE_BYTES, detect_encoding

    limit = segment_chars or settings.ingest_text_segment_chars
    read_size = settings.ingest_download_chunk_bytes
    buffer = ""
    page_number = 0
    with _open_binary(source) as handle:
        encoding = detect_encoding(handle.read(SAMPLE_BYTES))
        handle.seek(0)
        decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        while True:
            data = handle.read(read_size)
            buffer += decoder.decode(data, final=not data)
            while len(buffer) > limit:
                cut = _cut_position(buffer, limit)
                page_number += 1
                yield _coerce_section(page_number, buffer[:cut])
                buffer = buffer[cut:]
            if not data:
                break
    # Never empty after a cut, which leaves at least one character; an empty file is a page.
    yield _coerce_section(page_number + 1, buffer)


def _extract_txt_sections(content: DocumentSource) -> list[ExtractedSection]:
    return list(iter_txt_sections(content))


def _extract_docx_sections(content: DocumentSource) -> list[ExtractedSection]:
    # Lazy: archive_limits needs settings; page worker processes import this module without.
    from app.domains.documents.services.archive_limits import check_zip_expansion

    # C1 (R10-04): checked again before python-docx inflates anything (files stored before
    # 1.0.0 and any path that skipped the upload check); unreadable files fail below.
    check_zip_expansion(content, reject_unreadable=False)
    try:
        doc = DocxDocument(str(content) if isinstance(content, Path) else BytesIO(content))
    except Exception as exc:
        raise ValueError("malformed docx file") from exc

    from app.domains.documents.extraction.docx_text import DocxReader

    return [
        replace(_coerce_section(number, block.text), heading_level=block.heading_level)
        for number, block in enumerate(DocxReader(doc).blocks(), start=1)
    ]


def extract_pdf_pages_native(content: DocumentSource) -> list[ExtractedSection]:
    """Extract all PDF pages natively without raising on empty text.

    Used before OCR detection so scanned pages (empty text) are still returned
    and can be passed to the OCR detection and extraction stages.
    """
    return _extract_pdf_sections(content)


def iter_text_sections(*, file_type: str, content: DocumentSource) -> Iterator[ExtractedSection]:
    """Sections one by one; raises ``ValueError`` at the end when none has text."""
    normalized_type = file_type.strip().lower()
    sections: Iterator[ExtractedSection]
    if normalized_type == "pdf":
        sections = iter_pdf_sections(content)
    elif normalized_type == "txt":
        sections = iter_txt_sections(content)
    elif normalized_type == "docx":
        sections = iter(_extract_docx_sections(content))
    else:
        raise ValueError(f"unsupported file type: {file_type}")

    has_text = False
    for section in sections:
        has_text = has_text or bool(section.text)
        yield section
    if not has_text:
        raise ValueError("extracted document contains no text")


def extract_text_sections(*, file_type: str, content: DocumentSource) -> list[ExtractedSection]:
    return list(iter_text_sections(file_type=file_type, content=content))
