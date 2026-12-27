"""``OcrPageResult`` of a page from the word-level recognizer."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from app.domains.documents.ocr.pictures import read_pictures, scan_dpi
from app.domains.documents.ocr.recognizer import (
    Block,
    PageRecognizer,
    RecognizedTable,
)
from app.domains.documents.services.ocr_service import (
    OcrJob,
    OcrPageResult,
    failed_page,
    is_unpainted,
)


def _text(parts: Sequence[Sequence[Block]]) -> str:
    return "\n\n".join("\n".join(block.text for block in part) for part in parts)


def _blocks(parts: Sequence[Sequence[Block]]) -> list[dict[str, Any]]:
    return [{"text": b.text, "bbox": list(b.box)} for part in parts for b in part]


def _tables(tables: Iterable[RecognizedTable]) -> list[dict[str, Any]]:
    return [
        {
            "rows": table.rows,
            "row_boxes": [list(box) for box in table.row_boxes],
            "bbox": list(table.box),
            "confidence": round(table.confidence, 3),
        }
        for table in tables
    ]


class WordLevelReader:
    """Reads pages of an open document; an error is a failed page, never an exception."""

    def __init__(self, doc: Any, job: OcrJob) -> None:
        self._doc = doc
        self._job = job
        self._recognizer = PageRecognizer(
            job.languages,
            max_dpi=job.dpi,
            fixed_languages=job.fixed_languages,
            timeout=job.page_timeout_seconds or None,
            # Beside the source copy of the stage (INGEST_TEMP_DIR).
            folder=str(Path(doc.name).parent) if doc.name else None,
        )

    def __call__(self, number: int) -> OcrPageResult:
        try:
            page = self._doc[number - 1]
            return self._pictures(page, number) if self._job.pictures else self._page(page, number)
        except Exception as exc:
            # The message of an exception can hold words of the page; the type says enough.
            warning = f"OCR failed on page {number}: {type(exc).__name__}"
            return failed_page(number, self._job.languages, warning)

    def _page(self, page: Any, number: int) -> OcrPageResult:
        if is_unpainted(page):
            return OcrPageResult(number, "", self._job.languages, "completed")
        result = self._recognizer.read(page, scan_dpi=scan_dpi(page))
        return OcrPageResult(
            page_number=number,
            text=_text(result.parts),
            languages=result.languages,
            status="completed",
            # A blank page says nothing about the quality of the document.
            confidence=None if result.blank else result.confidence,
            tesseract_confidence=result.confidence if result.parts else None,
            blocks=_blocks(result.parts),
            tables=_tables(result.tables),
        )

    def _pictures(self, page: Any, number: int) -> OcrPageResult:
        found = read_pictures(page, self._recognizer)
        return OcrPageResult(
            page_number=number,
            text="",
            languages=self._job.languages,
            status="completed",
            pictures=[
                {
                    "bbox": list(picture.box),
                    "parts": [_blocks([part]) for part in picture.parts],
                    "tables": _tables(picture.tables),
                    "chart": picture.chart,
                }
                for picture in found
            ],
        )
