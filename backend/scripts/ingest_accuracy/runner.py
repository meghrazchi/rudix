"""Runs the pipeline's own extraction, cleaning, and chunking code over a file."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.domains.documents.chunking.config import ChunkingProfileConfig
from app.domains.documents.chunking.strategies.structured import StructuredStrategy
from app.domains.documents.extraction.models import page_to_section
from app.domains.documents.services.language_detection_service import detect_language_from_text
from app.domains.documents.services.ocr_detection import detect_ocr_need
from app.domains.documents.services.ocr_language_config import resolve_ocr_tesseract_string
from app.domains.documents.services.ocr_service import choose_recognizer, run_ocr
from app.domains.documents.services.text_extraction import iter_text_sections
from app.domains.documents.services.text_normalization import clean_extracted_sections
from app.workers.ingestion.page_workers.run import stream_document
from app.workers.ingestion.pages import carried_blocks, page_record, to_chunk_pages, to_sections
from app.workers.ingestion.stages.extract import _page_extras
from app.workers.ingestion.stages.page_sink import PageSink
from scripts.ocr_benchmark.runner import _Writer

_DOCUMENT = UUID(int=1)


async def _records(path: Path, file_type: str, language: str | None) -> list[dict[str, Any]]:
    """The page records the extract stage stores."""
    sink = PageSink(SimpleNamespace(), defer_ocr_candidates=file_type == "pdf")  # type: ignore[arg-type]
    writer = _Writer()
    sink.writer = writer  # type: ignore[assignment]
    if file_type != "pdf":
        for section in iter_text_sections(file_type=file_type, content=path):
            await sink.add(section, {})
    else:
        stream = stream_document(
            path, file_type="pdf", aligned_tables=settings.pdf_extraction_aligned_tables
        )
        for page in stream.pages():
            await sink.add(page_to_section(page), _page_extras(page), page)
        stream.close()
    options: dict[str, Any] = {
        "languages": resolve_ocr_tesseract_string(
            ocr_override=None, document_language=language, system_default="eng"
        ),
        "dpi": settings.ocr_image_dpi,
        "recognizer": choose_recognizer(settings.ocr_recognizer),
    }
    detection = detect_ocr_need(sink.stats, min_chars_per_page=sink.min_chars)
    result = pictures = None
    if file_type == "pdf" and detection.requires_ocr:
        result = run_ocr(path, detection.ocr_candidate_pages, **options)
    if sink.picture_pages:
        pictures = run_ocr(path, sink.picture_pages, pictures=True, **options)
    await sink.write_deferred(result, pictures)
    return [writer.records[slot] for slot in sorted(writer.records)]


def ingest(path: Path, file_type: str, language: str | None = None) -> tuple[list[Any], dict]:
    """The finished chunks and the seconds of each step."""
    seconds: dict[str, float] = {}

    def lap(name: str, since: float) -> float:
        now = time.perf_counter()
        seconds[name] = now - since
        return now

    now = time.perf_counter()
    records = asyncio.run(_records(path, file_type, language))
    now = lap("extract", now)
    cleaned, _stats = clean_extracted_sections(to_sections(records))
    detect_language_from_text("\n".join(section.text for section in cleaned))
    now = lap("clean", now)
    pages = to_chunk_pages(
        [
            page_record(section, **carried_blocks(record))
            for section, record in zip(cleaned, records, strict=True)
        ]
    )
    strategy = StructuredStrategy.from_profile(
        ChunkingProfileConfig(
            strategy="structured",
            chunk_size_tokens=settings.chunk_size_tokens,
            chunk_overlap_tokens=settings.chunk_overlap_tokens,
            strategy_options={"file_type": file_type},
        ),
        embedding_model="text-embedding-3-small",
        index_version="v1",
    )
    chunks = asyncio.run(strategy.chunk(document_id=_DOCUMENT, pages=pages))
    lap("chunk", now)
    return chunks, seconds
