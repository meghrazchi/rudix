from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import fitz  # type: ignore[import-untyped]

if TYPE_CHECKING:
    from app.domains.documents.services.text_extraction import ExtractedSection

# Minimum character count to consider a completed OCR page as high-quality.
_HIGH_QUALITY_CHAR_THRESHOLD = 100
_MEDIUM_QUALITY_CHAR_THRESHOLD = 30
PYMUPDF = "pymupdf"
TESSERACT = "tesseract"


def _char_density_confidence(text: str) -> float:
    """Estimate OCR quality from character density.

    Returns a value between 0.0 (no output) and 1.0 (high confidence).
    This is a lightweight proxy because PyMuPDF's Tesseract integration does
    not surface Tesseract word-level confidence scores directly.
    """
    char_count = len(text.strip())
    if char_count >= _HIGH_QUALITY_CHAR_THRESHOLD:
        return min(1.0, 0.7 + char_count / (_HIGH_QUALITY_CHAR_THRESHOLD * 10))
    if char_count >= _MEDIUM_QUALITY_CHAR_THRESHOLD:
        return (
            0.4
            + (char_count - _MEDIUM_QUALITY_CHAR_THRESHOLD)
            / (_HIGH_QUALITY_CHAR_THRESHOLD - _MEDIUM_QUALITY_CHAR_THRESHOLD)
            * 0.3
        )
    if char_count > 0:
        return char_count / _MEDIUM_QUALITY_CHAR_THRESHOLD * 0.4
    return 0.0


@dataclass
class OcrPageResult:
    page_number: int
    text: str
    languages: list[str]
    status: Literal["completed", "failed", "skipped"]
    warning: str | None = None
    confidence: float | None = None
    # Tesseract's own mean word confidence (0-1); the PyMuPDF engine does not report it.
    tesseract_confidence: float | None = None
    # JSON-ready, only from the word-level engine: lines or table rows in text order
    # ({"text", "bbox"}, page fractions), tables ({"rows", "row_boxes", "bbox", "confidence"}),
    # and the text of pictures ({"bbox", "parts", "tables", "chart"}).
    blocks: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    pictures: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class OcrDocumentResult:
    status: Literal["completed", "partial", "failed", "skipped"]
    pages: list[OcrPageResult]
    duration_ms: int
    languages: list[str]
    mode: str = ""
    avg_confidence: float | None = None
    avg_tesseract_confidence: float | None = None


def parse_languages(languages: str) -> list[str]:
    """Tesseract codes of a ``+`` or ``,`` delimited string."""
    raw_codes = [c for part in languages.split("+") for c in part.split(",") if c.strip()]
    return [lang.strip() for lang in raw_codes if lang.strip()]


def is_unpainted(page: Any) -> bool:
    """True when nothing is drawn on the page: no text, image, path, annotation, or field.

    Its rendering is a uniform white image, on which Tesseract finds no text, so rendering
    and recognition can be skipped with the same result.
    """
    try:
        return not page.get_bboxlog() and page.first_annot is None and page.first_widget is None
    except Exception:
        return False  # not provable: recognize the page


def recognize_page(doc: Any, page_number: int, *, languages: list[str], dpi: int) -> OcrPageResult:
    """Render and recognize one page; an error is a ``failed`` page, never an exception."""
    try:
        page = doc[page_number - 1]
        if is_unpainted(page):
            text = ""
        else:
            textpage = page.get_textpage_ocr(language="+".join(languages), dpi=dpi, full=True)
            text = page.get_text(textpage=textpage).strip()
        return OcrPageResult(
            page_number=page_number,
            text=text,
            languages=languages,
            status="completed",
            confidence=round(_char_density_confidence(text), 3),
        )
    except Exception as exc:
        return failed_page(page_number, languages, f"OCR failed on page {page_number}: {exc}")


@dataclass(frozen=True)
class OcrJob:
    """What to recognize with, JSON-ready (it is sent to the page worker processes).

    ``recognizer``: ``pymupdf`` (built-in Tesseract, one text block per page) or
    ``tesseract`` (the program: columns, rotation, tables, word confidence). ``pictures``
    reads only the pictures of pages that have a text layer.
    """

    languages: list[str]
    dpi: int
    recognizer: str = PYMUPDF
    fixed_languages: bool = False
    pictures: bool = False
    page_timeout_seconds: float = 0


def page_reader(doc: Any, job: OcrJob) -> Callable[[int], OcrPageResult]:
    if job.recognizer == PYMUPDF:
        return lambda number: recognize_page(doc, number, languages=job.languages, dpi=job.dpi)
    from app.domains.documents.ocr.page_reader import WordLevelReader

    return WordLevelReader(doc, job)


def choose_recognizer(setting: str) -> str:
    """``auto`` is the Tesseract program when it is installed, else PyMuPDF."""
    if setting != "auto":
        return setting
    from app.domains.documents.ocr.tesseract_cli import installed_languages

    return TESSERACT if installed_languages() else PYMUPDF


def failed_page(page_number: int, languages: list[str], warning: str) -> OcrPageResult:
    return OcrPageResult(
        page_number=page_number,
        text="",
        languages=languages,
        status="failed",
        warning=warning,
        confidence=0.0,
    )


def document_result(
    pages: list[OcrPageResult], *, languages: list[str], started_at: float
) -> OcrDocumentResult:
    """Document status and mean confidence of the recognized pages."""
    completed = [p for p in pages if p.status == "completed"]
    failed = sum(1 for p in pages if p.status == "failed")
    overall: Literal["completed", "partial", "failed", "skipped"] = "completed"
    if failed > 0:
        overall = "partial" if completed else "failed"
    confidences = [p.confidence for p in completed if p.confidence is not None]
    words = [p.tesseract_confidence for p in completed if p.tesseract_confidence is not None]
    return OcrDocumentResult(
        status=overall,
        pages=pages,
        duration_ms=int((time.monotonic() - started_at) * 1000),
        languages=languages,
        avg_confidence=round(sum(confidences) / len(confidences), 3) if confidences else None,
        avg_tesseract_confidence=round(sum(words) / len(words), 3) if words else None,
    )


def run_ocr(
    content: bytes | Path,
    candidate_pages: list[int],
    *,
    languages: str = "eng",
    dpi: int = 300,
    page_timeout_seconds: int = 60,
    max_pages: int = 100,
    cancelled: threading.Event | None = None,
    recognizer: str = PYMUPDF,
    fixed_languages: bool = False,
    pictures: bool = False,
) -> OcrDocumentResult:
    """Run OCR one page at a time in this process (see ``OcrJob`` for the engines).

    The default is PyMuPDF's built-in Tesseract, the reference of the docproc parity corpus;
    the extract stage passes the engine ``OCR_RECOGNIZER`` selects. ``content`` may be a file
    path (R06-02): each candidate page is then loaded and rendered on its own. The page
    timeout cannot be enforced in this process, so it has no effect;
    ``cancelled`` stops the run before the next page.
    """
    started_at = time.monotonic()
    lang_list = parse_languages(languages)
    limited_pages = candidate_pages[:max_pages]

    if not limited_pages:
        return OcrDocumentResult(status="skipped", pages=[], duration_ms=0, languages=lang_list)

    try:
        if isinstance(content, Path):
            doc = fitz.open(content)
        else:
            doc = fitz.open(stream=content, filetype="pdf")
    except Exception as exc:
        warning = f"PDF open failed: {exc}"
        pages = [failed_page(p, lang_list, warning) for p in limited_pages]
        result = document_result(pages, languages=lang_list, started_at=started_at)
        result.avg_confidence = 0.0
        return result

    ocr_pages: list[OcrPageResult] = []
    job = OcrJob(lang_list, dpi, recognizer, fixed_languages, pictures)
    try:
        read = page_reader(doc, job)
        for page_number in limited_pages:
            if cancelled is not None and cancelled.is_set():
                break
            ocr_pages.append(read(page_number))
    finally:
        doc.close()
    return document_result(ocr_pages, languages=lang_list, started_at=started_at)


def merge_ocr_with_sections(
    native_sections: list[ExtractedSection],
    ocr_result: OcrDocumentResult,
    *,
    min_chars_per_page: int = 30,
) -> list[ExtractedSection]:
    from app.domains.documents.services.text_extraction import _coerce_section

    ocr_text_by_page = {
        p.page_number: p.text for p in ocr_result.pages if p.status == "completed" and p.text
    }

    merged: list[ExtractedSection] = []
    for section in native_sections:
        if section.char_count < min_chars_per_page and section.page_number in ocr_text_by_page:
            merged.append(
                _coerce_section(section.page_number, ocr_text_by_page[section.page_number])
            )
        else:
            merged.append(section)
    return merged
