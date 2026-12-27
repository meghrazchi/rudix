"""Runs the extract stage's own page functions over the benchmark pages and scores them."""

from __future__ import annotations

import asyncio
import resource
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from app.core.config import settings
from app.domains.documents.extraction.extraction_service import stream_document
from app.domains.documents.extraction.models import page_to_section
from app.domains.documents.services.ocr_detection import detect_ocr_need
from app.domains.documents.services.ocr_language_config import resolve_ocr_tesseract_string
from app.domains.documents.services.ocr_service import choose_recognizer, run_ocr
from app.workers.ingestion.stages.extract import _page_extras
from app.workers.ingestion.stages.page_sink import PageSink
from scripts.ocr_benchmark.corpus import Case
from scripts.ocr_benchmark.metrics import cell_f1, cer, label_recall, wer


class _Writer:
    """Stands in for the artifact store."""

    def __init__(self) -> None:
        self.records: dict[int, dict[str, Any]] = {}
        self._slot = 0

    def reserve(self) -> int:
        self._slot += 1
        return self._slot

    async def add(self, record: dict[str, Any], *, slot: int | None = None) -> None:
        self.records[self.reserve() if slot is None else slot] = record

    async def flush(self) -> None:
        return None


def cpu_seconds() -> float:
    usages = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    return sum(usage.ru_utime + usage.ru_stime for usage in usages)


def extract(path: Path, *, language: str | None = None) -> list[dict[str, Any]]:
    """The page records the extract stage would store for a PDF (pages one at a time)."""
    return asyncio.run(_extract(path, language))


async def _extract(path: Path, language: str | None) -> list[dict[str, Any]]:
    sink = PageSink(SimpleNamespace(), defer_ocr_candidates=True)  # type: ignore[arg-type]
    writer = _Writer()
    sink.writer = writer  # type: ignore[assignment]
    stream = stream_document(
        path, file_type="pdf", aligned_tables=settings.pdf_extraction_aligned_tables
    )
    for page in stream.pages():
        await sink.add(page_to_section(page), _page_extras(page), page)
    stream.close()
    options = {
        "languages": resolve_ocr_tesseract_string(
            ocr_override=None, document_language=language, system_default="eng"
        ),
        "dpi": settings.ocr_image_dpi,
        "recognizer": choose_recognizer(settings.ocr_recognizer),
    }
    detection = detect_ocr_need(sink.stats, min_chars_per_page=sink.min_chars)
    result = pictures = None
    if detection.requires_ocr:
        result = run_ocr(path, detection.ocr_candidate_pages, **options)
    if sink.picture_pages:
        pictures = run_ocr(path, sink.picture_pages, pictures=True, **options)
    await sink.write_deferred(result, pictures)
    return [writer.records[slot] for slot in sorted(writer.records)]


def score(case: Case, records: list[dict[str, Any]]) -> dict[str, float]:
    text = "\n".join(str(record["text"]) for record in records)
    result: dict[str, float] = {}
    if case.text:
        result["cer"], result["wer"] = cer(case.text, text), wer(case.text, text)
    if case.tables:
        tables = [table["json_data"] for record in records for table in record.get("tables", [])]
        result["f1"] = cell_f1(case.tables, tables)
    if case.labels:
        result["recall"] = label_recall(case.labels, text)
    return result


def measure(case: Case, path: Path) -> dict[str, float]:
    started, cpu = time.perf_counter(), cpu_seconds()
    records = extract(path, language=case.language)
    seconds = {
        "seconds": (time.perf_counter() - started) / case.pages,
        "cpu": (cpu_seconds() - cpu) / case.pages,
    }
    return {**score(case, records), **seconds}
