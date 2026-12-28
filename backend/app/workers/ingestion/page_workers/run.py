"""OCR and PDF extraction on page worker processes, with the in-process path as fallback."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path
from types import MappingProxyType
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
    PYMUPDF,
    OcrDocumentResult,
    OcrJob,
    OcrPageResult,
    document_result,
    failed_page,
    parse_languages,
)
from app.domains.documents.services.ocr_service import run_ocr as run_ocr_in_process
from app.domains.documents.services.text_extraction import DocumentSource
from app.workers.ingestion.errors import DocumentPipelineTransientError
from app.workers.ingestion.page_workers.codec import (
    decode_ocr_page,
    decode_pdf_page,
    encode_ocr_page,
    encode_pdf_page,
)
from app.workers.ingestion.page_workers.pool import PageLost, PagePool, PagesCancelled
from app.workers.ingestion.page_workers.process import OPEN_FAILED, PageWorkersUnavailable
from app.workers.ingestion.page_workers.slots import host_budget, host_slots
from app.workers.time_limits import longest_hard_limit

logger = get_logger("worker.ingestion")

PARALLEL = "parallel"
IN_PROCESS = "in_process"
_TIMED_OUT = "page timed out"
# Document, organization, and run of the stage, for the log lines of its page workers. Read
# where the pages are requested: the threads of the pool do not inherit the context.
_log_ids: ContextVar[Mapping[str, str]] = ContextVar(
    "page_worker_log_ids", default=MappingProxyType({})
)


@contextmanager
def page_log_ids(*, document_id: str, organization_id: str, run_id: str) -> Iterator[None]:
    token = _log_ids.set(
        {"document_id": document_id, "organization_id": organization_id, "run_id": run_id}
    )
    try:
        yield
    finally:
        _log_ids.reset(token)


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


def _unavailable(kind: str, error: PageWorkersUnavailable, log_ids: Mapping[str, str]) -> None:
    """The pages run in this process instead. Only processes that do not start are an
    operator's problem; a file that cannot be opened is reported by the in-process path."""
    record_page_worker_lost(kind, error.reason)
    if error.reason == OPEN_FAILED:
        logger.info(
            "ingestion.page_workers_open_failed", kind=kind, error_type=str(error), **log_ids
        )
        return
    logger.warning("ingestion.page_workers_unavailable", kind=kind, reason=str(error), **log_ids)


def _page_lost(stage: str, error: PageLost) -> DocumentPipelineTransientError:
    """Never an empty page: the document would be indexed without that page's text."""
    return DocumentPipelineTransientError(
        stage=stage,
        code="PAGE_WORKER_LOST",
        category="infrastructure",
        message=f"The process of page {error.page} ended twice ({error.reason})",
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
    """``ocr_service.run_ocr`` with the pages spread over page worker processes.

    ``page_timeout_seconds`` has no effect here, as in ``ocr_service``; the limit of a page
    process is ``INGEST_OCR_PAGE_TIMEOUT_SECONDS``.
    """
    started_at = time.monotonic()
    pages = candidate_pages[:max_pages]
    chosen = plan(len(pages)) if isinstance(content, Path) else None
    in_process = partial(
        run_ocr_in_process,
        content,
        languages=languages,
        dpi=dpi,
        page_timeout_seconds=page_timeout_seconds,
        cancelled=cancelled,
        recognizer=recognizer,
        fixed_languages=fixed_languages,
        pictures=pictures,
    )
    if chosen is None:
        record_ingest_pages("ocr", IN_PROCESS, len(pages))
        return in_process(pages, max_pages=max_pages)
    codes = parse_languages(languages)
    results: list[OcrPageResult] = []
    timeout = settings.ingest_ocr_page_timeout_seconds
    job = OcrJob(codes, dpi, recognizer, fixed_languages, pictures, timeout)
    pool = _ocr_pool(Path(str(content)), pages, job, cancelled, chosen)
    try:
        with closing(iter(pool)) as finished:
            for data in finished:
                results.append(decode_ocr_page(data))
    except PagesCancelled:
        record_ingest_pages("ocr", PARALLEL, len(results))
    except PageLost as exc:
        raise _page_lost("ocr", exc) from exc
    except PageWorkersUnavailable as exc:
        _unavailable("ocr", exc, _log_ids.get())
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
    path: Path,
    pages: list[int],
    ocr: OcrJob,
    cancelled: threading.Event | None,
    chosen: Plan,
) -> PagePool:
    def timed_out(page: int) -> dict[str, Any]:
        warning = f"OCR failed on page {page}: {_TIMED_OUT}"
        return encode_ocr_page(failed_page(page, ocr.languages, warning))

    timeout = settings.ingest_ocr_page_timeout_seconds
    job = {"kind": "ocr", "ocr": asdict(ocr), **_job_limits(path, timeout)}
    return PagePool(
        job,
        pages,
        batch=1,
        workers=chosen.workers,
        slots=host_slots(chosen.budget),
        timed_out_page=timed_out if timeout else None,
        cancelled=cancelled,
        log_ids=_log_ids.get(),
    )


def _job_limits(path: Path, timeout: int) -> dict[str, Any]:
    """Without a page time limit the child still ends itself after the longest task limit,
    where the kernel does not end it together with its task (not on Linux)."""
    return {
        "path": str(path),
        "page_timeout_seconds": timeout or longest_hard_limit(settings),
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
        self._log_ids = _log_ids.get()
        self._cancelled = threading.Event()

    def cancel(self) -> None:
        """Make a step in progress end early; called from another thread."""
        self._cancelled.set()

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
            except PageLost as exc:
                raise _page_lost("extract", exc) from exc
            except PageWorkersUnavailable as exc:
                _unavailable("pdf", exc, self._log_ids)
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
            timed_out_page=(
                (lambda page: encode_pdf_page(failed_page_outcome(page, _TIMED_OUT)))
                if timeout
                else None
            ),
            cancelled=self._cancelled,
            log_ids=self._log_ids,
        )


def stream_document(source: DocumentSource, *, file_type: str, **options: Any) -> ExtractionStream:
    """``extraction_service.stream_document`` with page workers for a PDF on disk."""
    if file_type.strip().lower() == "pdf" and isinstance(source, Path):
        return ParallelPdfStream(source, **options)
    return stream_in_process(source, file_type=file_type, **options)
