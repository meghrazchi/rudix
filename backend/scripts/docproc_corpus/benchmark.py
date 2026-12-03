"""Stage workloads and measurement of the Python ingestion path (1.5.0, R15-01).

Each stage of the plan's CPU-bound list is run over the corpus in its own subprocess, so the
reported peak memory is that stage's own high-water mark and not the driver's. A stage run is
repeated; wall time, process CPU time, and units (pages) are recorded per repeat. Nothing here
estimates: a stage that cannot run in this environment is reported as skipped with the reason.
"""

from __future__ import annotations

import asyncio
import json
import resource
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

from scripts.docproc_corpus.manifest import CORPUS_DIR, load_golden, load_manifest

SCRIPT = Path(__file__).resolve().parents[1] / "ingest_stage_benchmark.py"
SKIP_TAGS = {"hostile"}


@dataclass(frozen=True)
class StageSpec:
    key: str
    label: str
    plan_row: int


STAGES: tuple[StageSpec, ...] = (
    StageSpec("ocr", "OCR (Tesseract through PyMuPDF, 300 dpi)", 1),
    StageSpec("pdf_structured", "PDF text, layout, tables (structured engine)", 2),
    StageSpec("pdf_text", "PDF plain text (legacy engine)", 2),
    StageSpec("chunk", "Chunking and tokenization (token_recursive)", 3),
    StageSpec("docx_txt_extract", "DOCX and TXT extraction", 4),
    StageSpec("normalize", "Normalization", 5),
    StageSpec("dlp", "DLP scan", 6),
    StageSpec("language", "Language detection", 7),
    StageSpec("hash", "Hashing (files and chunks, SHA-256)", 8),
)


def _files(tags: set[str] | None = None, types: set[str] | None = None) -> list[dict[str, Any]]:
    records = []
    for record in load_manifest()["files"]:
        if SKIP_TAGS & set(record["tags"]):
            continue
        if types and record["file_type"] not in types:
            continue
        if tags and not tags & set(record["tags"]):
            continue
        records.append(record)
    return records


def _path(record: dict[str, Any]) -> Path:
    return CORPUS_DIR / "files" / record["name"]


def _native_sections(types: set[str]) -> list[Any]:
    from app.domains.documents.services.text_extraction import extract_text_sections

    sections: list[Any] = []
    for record in _files(types=types):
        try:
            sections.extend(
                extract_text_sections(file_type=record["file_type"], content=_path(record))
            )
        except ValueError:
            continue  # scanned PDFs have no native text; OCR text is added from the golden
    return sections


def corpus_sections() -> list[Any]:
    """Every extractable page of the corpus (native text plus the golden OCR text)."""
    from app.domains.documents.services.text_extraction import ExtractedSection

    sections = _native_sections({"pdf", "docx", "txt"})
    for record in _files(tags={"ocr"}):
        for page in load_golden(record["name"])["ocr"]["pages"]:
            sections.append(ExtractedSection(page["page_number"], page["text"], len(page["text"])))
    return sections


def prepare(stage: str) -> tuple[Callable[[], int], str]:
    """Return the timed callable (returns units processed) and the unit name."""
    if stage == "ocr":
        return _ocr_workload()
    if stage in ("pdf_structured", "pdf_text"):
        return _pdf_workload(stage == "pdf_structured")
    if stage == "docx_txt_extract":
        return _text_extract_workload()
    sections = corpus_sections()
    if stage == "normalize":
        return _normalize_workload(sections)
    if stage == "dlp":
        return _dlp_workload(sections)
    if stage == "language":
        return _language_workload(sections)
    if stage == "chunk":
        return _chunk_workload(sections)
    if stage == "hash":
        return _hash_workload(sections)
    raise ValueError(f"unknown stage {stage!r}")


def _ocr_workload() -> tuple[Callable[[], int], str]:
    from app.domains.documents.services.ocr_service import run_ocr

    jobs = [(r, load_golden(r["name"])["ocr"]["candidate_pages"]) for r in _files(tags={"ocr"})]

    def run() -> int:
        pages = 0
        for record, candidates in jobs:
            result = run_ocr(
                _path(record), candidates, languages=record["ocr_languages"], dpi=300, max_pages=100
            )
            pages += sum(1 for p in result.pages if p.status == "completed")
        return pages

    return run, "page"


def _pdf_workload(structured: bool) -> tuple[Callable[[], int], str]:
    from app.domains.documents.extraction.extraction_service import extract_document
    from app.domains.documents.services.text_extraction import iter_pdf_sections

    records = [r for r in _files(types={"pdf"}) if "scanned_pdf" not in r["tags"]]

    def run() -> int:
        pages = 0
        for record in records:
            if structured:
                result = extract_document(
                    _path(record),
                    file_type="pdf",
                    min_chars_per_page=30,
                    max_pages=500,
                    enable_table_extraction=True,
                    enable_image_extraction=True,
                )
                pages += result.page_count
            else:
                pages += sum(1 for _ in iter_pdf_sections(_path(record)))
        return pages

    return run, "page"


def _text_extract_workload() -> tuple[Callable[[], int], str]:
    from app.domains.documents.services.text_extraction import extract_text_sections

    records = _files(types={"docx", "txt"})

    def run() -> int:
        sections = 0
        for record in records:
            try:
                sections += len(
                    extract_text_sections(file_type=record["file_type"], content=_path(record))
                )
            except ValueError:
                continue
        return sections

    return run, "section"


def _normalize_workload(sections: list[Any]) -> tuple[Callable[[], int], str]:
    from app.domains.documents.services.text_normalization import clean_extracted_sections

    return lambda: len(clean_extracted_sections(sections)[0]), "page"


def _dlp_workload(sections: list[Any]) -> tuple[Callable[[], int], str]:
    from app.domains.documents.services.dlp_service import scan_text_for_dlp

    text = "\n".join(s.text for s in sections if s.text)

    def run() -> int:
        scan_text_for_dlp(text, enabled=True, action="quarantine", min_findings=3)
        return len(sections)

    return run, "page"


def _language_workload(sections: list[Any]) -> tuple[Callable[[], int], str]:
    from app.domains.documents.services.language_detection_service import (
        detect_language_from_text,
    )

    text = "\n".join(s.text for s in sections if s.text)

    def run() -> int:
        detect_language_from_text(text)
        return len(sections)

    return run, "page"


def _chunk_workload(sections: list[Any]) -> tuple[Callable[[], int], str]:
    from uuid import UUID

    from app.domains.documents.services.chunking_service import ChunkingService

    def run() -> int:
        service = ChunkingService(
            strategy="token_recursive",
            chunk_size_tokens=700,
            chunk_overlap_tokens=120,
            embedding_model="corpus-embedding",
            index_version="corpus-v1",
        )
        asyncio.run(service.chunk(document_id=UUID(int=1), pages=sections))
        return len(sections)

    return run, "page"


def _hash_workload(sections: list[Any]) -> tuple[Callable[[], int], str]:
    import hashlib

    from app.domains.documents.chunking.hashing import compute_chunk_hash

    blobs = [_path(r).read_bytes() for r in load_manifest()["files"]]

    def run() -> int:
        for blob in blobs:
            hashlib.sha256(blob).hexdigest()
        for section in sections:
            compute_chunk_hash(section.text)
        return len(sections)

    return run, "page"


def _peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux kilobytes.
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def measure(stage: str, repeats: int) -> dict[str, Any]:
    """Run one stage workload ``repeats`` times in this process (the worker mode)."""
    run, unit = prepare(stage)
    before_mb = _peak_rss_mb()
    runs = []
    for _ in range(repeats):
        wall, cpu = time.perf_counter(), time.process_time()
        units = run()
        runs.append(
            {
                "wall_s": time.perf_counter() - wall,
                "cpu_s": time.process_time() - cpu,
                "units": units,
            }
        )
    return {
        "stage": stage,
        "unit": unit,
        "runs": runs,
        "peak_rss_added_mb": max(0.0, _peak_rss_mb() - before_mb),
    }


def summarize(measurement: dict[str, Any]) -> dict[str, Any]:
    runs = measurement["runs"]
    wall = median(r["wall_s"] for r in runs)
    cpu = median(r["cpu_s"] for r in runs)
    units = runs[0]["units"]
    return {
        "stage": measurement["stage"],
        "unit": measurement["unit"],
        "units": units,
        "wall_s": wall,
        "cpu_s": cpu,
        "units_per_s": units / wall if wall > 0 else None,
        "peak_rss_added_mb": measurement["peak_rss_added_mb"],
        "repeats": len(runs),
    }


def run_stage_subprocess(stage: str, repeats: int, timeout: int = 900) -> dict[str, Any]:
    """Measure one stage in a fresh interpreter; a failure is reported, not hidden."""
    try:
        done = subprocess.run(
            [sys.executable, str(SCRIPT), "--worker", stage, "--repeats", str(repeats)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"stage": stage, "skipped": f"timed out after {timeout} s"}
    lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
    if done.returncode != 0 or not lines:
        return {"stage": stage, "skipped": f"worker failed (exit {done.returncode})"}
    return summarize(json.loads(lines[-1]))
