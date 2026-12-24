"""OCR and PDF extraction on page worker processes, with the in-process path as fallback."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ingest import record_ingest_pages, record_page_worker_lost
from app.domains.documents.extraction.extraction_service import ExtractionStream
from app.domains.documents.extraction.extraction_service import (
    stream_document as stream_in_process,
)
from app.domains.documents.extraction.pdf_engine import (
    PageOutcome,
    PdfExtractionStream,
    failed_page_outcome,
)
from app.domains.documents.services.ocr_service import (
    OcrDocumentResult,
    OcrPageResult,
    document_result,
    failed_page,
    parse_languages,
)
from app.domains.documents.services.ocr_service import run_ocr as run_ocr_in_process
from app.domains.documents.services.text_extraction import DocumentSource
from app.workers.ingestion.page_workers.codec import (
    decode_ocr_page,
    decode_pdf_page,
    encode_ocr_page,
    encode_pdf_page,
)
from app.workers.ingestion.page_workers.pool import PagePool, PageWorkersUnavailable
from app.workers.ingestion.page_workers.slots import host_budget, host_slots

logger = get_logger("worker.ingestion")

PARALLEL = "parallel"
IN_PROCESS = "in_process"
_LOST_REASONS = {"timed_out": "page timed out", "crashed": "page worker process ended"}


@dataclass(frozen=True)
class Plan:
    workers: int
    budget: int


def plan(batches: int) -> Plan | None:
    """How many processes a job with this many batches gets; None runs it in process."""
    wanted = min(settings.ingest_page_workers, batches)
    if wanted < 2:
        return None
    budget = host_budget()
    workers = min(wanted, budget)
    return Plan(workers=workers, budget=budget) if workers >= 2 else None


def _unavailable(kind: str, error: PageWorkersUnavailable) -> None:
    record_page_worker_lost(kind, "unavailable")
    logger.warning("ingestion.page_workers_unavailable", kind=kind, reason=str(error))


def run_ocr(
    content: bytes | Path,
    candidate_pages: list[int],
    *,
    languages: str = "eng",
    dpi: int = 300,
    page_timeout_seconds: int = 60,
    max_pages: int = 100,
    cancelled: threading.Event | None = None,
) -> OcrDocumentResult:
    """``ocr_service.run_ocr`` with the pages spread over page worker processes."""
    started_at = time.monotonic()
    pages = candidate_pages[:max_pages]
    chosen = plan(len(pages)) if isinstance(content, Path) else None
    in_process = partial(
        run_ocr_in_process, content, languages=languages, dpi=dpi, cancelled=cancelled
    )
    if chosen is None:
        record_ingest_pages("ocr", IN_PROCESS, len(pages))
        return in_process(pages, max_pages=max_pages)
    codes = parse_languages(languages)
    results: list[OcrPageResult] = []
    pool = _ocr_pool(Path(str(content)), pages, codes, dpi, page_timeout_seconds, chosen)
    try:
        with closing(iter(pool)) as finished:
            for data in finished:
                results.append(decode_ocr_page(data))
                if cancelled is not None and cancelled.is_set():
                    break
    except PageWorkersUnavailable as exc:
        _unavailable("ocr", exc)
        record_ingest_pages("ocr", PARALLEL, len(results))
        rest = in_process(pages[len(results) :], max_pages=len(pages))
        record_ingest_pages("ocr", IN_PROCESS, len(pages) - len(results))
        if not results:
            return rest
        results += rest.pages
    else:
        record_ingest_pages("ocr", PARALLEL, len(results))
    return document_result(results, languages=codes, started_at=started_at)


def _ocr_pool(
    path: Path, pages: list[int], codes: list[str], dpi: int, timeout: float, chosen: Plan
) -> PagePool:
    def lost(page: int, reason: str) -> dict[str, Any]:
        warning = f"OCR failed on page {page}: {_LOST_REASONS[reason]}"
        return encode_ocr_page(failed_page(page, codes, warning))

    job = {"kind": "ocr", "languages": codes, "dpi": dpi, **_job_limits(path, timeout)}
    return PagePool(
        job,
        pages,
        batch=1,
        workers=chosen.workers,
        slots=host_slots(chosen.budget),
        lost_page=lost,
    )


def _job_limits(path: Path, timeout: float) -> dict[str, Any]:
    return {
        "path": str(path),
        "page_timeout_seconds": timeout,
        "max_rss_mb": settings.ingest_memory_ceiling_mb,
    }


class ParallelPdfStream(PdfExtractionStream):
    """``PdfExtractionStream`` whose pages come from page worker processes.

    The document profile, totals, warnings, and snapshot are built by the parent class from
    the pages in order, exactly as on the in-process path.
    """

    def __init__(self, source: Path, **options: Any) -> None:
        super().__init__(source, **options)
        self._path = source
        self._options = options

    def _page_results(self, count: int) -> Iterator[PageOutcome]:
        batch = settings.ingest_pdf_batch_pages
        large = count >= settings.ingest_pdf_parallel_min_pages
        chosen = plan(-(-count // batch)) if large else None
        done = 0
        if chosen is not None:
            try:
                with closing(iter(self._pool(count, batch, chosen))) as finished:
                    for data in finished:
                        yield decode_pdf_page(data)
                        done += 1
            except PageWorkersUnavailable as exc:
                _unavailable("pdf", exc)
            record_ingest_pages("pdf", PARALLEL, done)
        for page_number in range(done + 1, count + 1):
            yield self.extract_page(page_number)
        record_ingest_pages("pdf", IN_PROCESS, count - done)

    def _pool(self, count: int, batch: int, chosen: Plan) -> PagePool:
        timeout = settings.ingest_pdf_page_timeout_seconds
        return PagePool(
            {"kind": "pdf", "options": self._options, **_job_limits(self._path, timeout)},
            range(1, count + 1),
            batch=batch,
            workers=chosen.workers,
            slots=host_slots(chosen.budget),
            lost_page=lambda page, reason: encode_pdf_page(
                failed_page_outcome(page, _LOST_REASONS[reason])
            ),
        )


def stream_document(source: DocumentSource, *, file_type: str, **options: Any) -> ExtractionStream:
    """``extraction_service.stream_document`` with page workers for a PDF on disk."""
    if file_type.strip().lower() == "pdf" and isinstance(source, Path):
        return ParallelPdfStream(source, **options)
    return stream_in_process(source, file_type=file_type, **options)
