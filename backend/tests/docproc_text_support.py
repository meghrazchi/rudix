"""Shared fixtures for the docproc text stage tests (R15-06).

The docproc service is emulated with the Python implementation: these helpers build the
``/v1/normalize-scan`` and ``/v1/chunk`` result documents and manifests in the Rust layout
(the Rust crate's own ``python_parity`` test proves both produce the same output).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import Any
from uuid import UUID

from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.dlp_service import (
    scan_text_for_dlp,
)
from app.domains.documents.services.language_detection_service import (
    detect_language_from_text,
)
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import clean_extracted_sections
from app.workers.ingestion.docproc_text import (
    ChunkJobSpec,
    CleanOutcome,
    chunk_job_spec,
)
from app.workers.ingestion.stages.chunk import chunk_fingerprint
from app.workers.ingestion.stages.clean_detect import clean_fingerprint

SECRET = "s" * 32
ORG = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f"
DOC = UUID("5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c")
SCAN_KEY = f"uploads/{ORG}/u/{DOC}/docproc/base/clean-rust.json"
CHUNK_KEY = f"uploads/{ORG}/u/{DOC}/docproc/base/chunk-rust.json"
PII_TEXT = (
    "Payroll memo for the finance team.\n\nEmployee SSN 123-45-6789 and 123-45-6780, "
    "contact jane.doe@corp.io or 555-123-4567 for card 4111 1111 1111 1111."
)
PAGES = [(1, "Intro\x00  page\t\tone has enough text."), (2, PII_TEXT), (3, "  ")]


# --- emulated docproc results (the Rust layout, built with the Python implementation) ----


def result_manifest(kind: str, key: str, raw: bytes, **extra: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "kind": kind,
        "engine": "docproc",
        "result_key": key,
        "result_sha256": hashlib.sha256(raw).hexdigest(),
        "result_bytes": len(raw),
        "reused": False,
        **extra,
    }


def scan_result(pages: list[tuple[int, str]], key: str = SCAN_KEY) -> tuple[bytes, dict]:
    sections = [ExtractedSection(n, t, len(t)) for n, t in pages]
    cleaned, stats = clean_extracted_sections(sections)
    joined = "\n".join(s.text for s in cleaned if s.text)
    language = detect_language_from_text(joined)
    dlp = scan_text_for_dlp(joined, enabled=True, action="warn", min_findings=1)
    document = {
        "version": 1,
        "engine": "docproc",
        "duration_ms": 1,
        "pages": [
            {"page_number": s.page_number, "text": s.text, "char_count": len(s.text)}
            for s in cleaned
        ],
        "stats": asdict(stats),
        "language": {"code": language.language_code, "confidence": language.confidence},
        "dlp": {
            "findings": [asdict(f) for f in dlp.findings],
            "total_findings": dlp.total_findings,
            "skipped": dlp.skipped,
        },
        "source_sha256": "0" * 64,
        "options_digest": "1" * 64,
    }
    raw = json.dumps(document).encode()
    fingerprint = clean_fingerprint(CleanOutcome(cleaned, stats)).to_record()
    manifest = result_manifest(
        "normalize-scan", key, raw, page_count=len(cleaned), fingerprint=fingerprint
    )
    return raw, manifest


def chunking_service(spec: ChunkJobSpec) -> ChunkingService:
    return ChunkingService(
        strategy=spec.strategy,
        chunk_size_tokens=spec.chunk_size_tokens,
        chunk_overlap_tokens=spec.chunk_overlap_tokens,
        embedding_model=spec.embedding_model,
        index_version=spec.index_version,
    )


def python_chunks(pages: list[tuple[int, str]], spec: ChunkJobSpec) -> list[Any]:
    """The Python strategy's chunks; on a thread, as callers may run inside an event loop."""
    sections = [ExtractedSection(n, t, len(t)) for n, t in pages]
    coroutine = chunking_service(spec).chunk(document_id=DOC, pages=sections)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


def chunk_result(
    pages: list[tuple[int, str]], spec: ChunkJobSpec, key: str = CHUNK_KEY
) -> tuple[bytes, dict]:
    chunks = python_chunks(pages, spec)
    document = {
        "version": 1,
        "engine": "docproc",
        "duration_ms": 1,
        "strategy": spec.strategy,
        "strategy_version": "1.0",
        "encoding": spec.encoding,
        "chunks": [
            {
                "chunk_index": c.chunk_index,
                "page_number": c.page_number,
                "text": c.text,
                "token_count": c.token_count,
                "section_path": c.section_path,
                "block_type": c.block_type,
            }
            for c in chunks
        ],
        "source_sha256": "0" * 64,
        "options_digest": "1" * 64,
    }
    raw = json.dumps(document).encode()
    manifest = result_manifest(
        "chunk",
        key,
        raw,
        strategy=spec.strategy,
        chunk_count=len(chunks),
        fingerprint=chunk_fingerprint(chunks).to_record(),
    )
    return raw, manifest


def job_spec(strategy: str = "heading_aware") -> ChunkJobSpec:
    spec = chunk_job_spec(
        ChunkingService(
            strategy=strategy,
            chunk_size_tokens=40,
            chunk_overlap_tokens=8,
            embedding_model="text-embedding-3-small",
            index_version="v1",
        )
    )
    assert spec is not None
    return spec


def rehash(raw_document: dict[str, Any], manifest: dict[str, Any]) -> bytes:
    raw = json.dumps(raw_document).encode()
    manifest["result_bytes"] = len(raw)
    manifest["result_sha256"] = hashlib.sha256(raw).hexdigest()
    return raw
