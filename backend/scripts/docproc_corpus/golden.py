"""Golden outputs of the Python ingestion implementation for one corpus file (R15-01).

The Rust service must reproduce these (exactly for chunks, tokens, hashes, DLP, cleaning,
language; within thresholds for OCR and layout). Chunk text is stored as hashes only; page
text is stored for small files so a parity diff can show where outputs part.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import UUID

import tiktoken

from app.domains.documents.chunking.hashing import compute_chunk_hash
from app.domains.documents.chunking.registry import get_registry
from app.domains.documents.extraction.extraction_service import extract_document
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.dlp_service import scan_text_for_dlp
from app.domains.documents.services.language_detection_service import detect_language_from_text
from app.domains.documents.services.ocr_service import merge_ocr_with_sections, run_ocr
from app.domains.documents.services.text_extraction import (
    ExtractedSection,
    extract_text_sections,
    iter_pdf_sections,
)
from app.domains.documents.services.text_normalization import clean_extracted_sections

PARAMS: dict[str, Any] = {
    "chunk_size_tokens": 700,
    "chunk_overlap_tokens": 120,
    "embedding_model": "corpus-embedding",
    "index_version": "corpus-v1",
    "min_chars_per_page": 30,
    "ocr_dpi": 300,
    "ocr_max_pages": 100,
    "dlp_action": "quarantine",
    "dlp_min_findings": 3,
    "tokenizer": "cl100k_base",
    "pdf_max_pages": 500,
}


def runtime_params() -> dict[str, Any]:
    """The fixed parameters plus the settings the extraction depends on."""
    from app.core.config import settings

    return {**PARAMS, "text_segment_chars": settings.ingest_text_segment_chars}


SMALL_TEXT_CHARS = 20_000
_DOCUMENT_ID = UUID(int=1)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _error(exc: Exception, path: Path | None = None) -> dict[str, str]:
    """Error class and message, with the machine-specific file path masked."""
    message = str(exc)
    if path is not None:
        message = message.replace(str(path), "<file>")
    return {"type": type(exc).__name__, "message": message[:200]}


def _page_record(section: ExtractedSection, *, keep_text: bool) -> dict[str, Any]:
    record: dict[str, Any] = {
        "page_number": section.page_number,
        "char_count": section.char_count,
        "text_sha256": sha256_hex(section.text),
    }
    if keep_text and section.char_count <= SMALL_TEXT_CHARS:
        record["text"] = section.text
    return record


def _native_sections(path: Path, file_type: str) -> list[ExtractedSection]:
    if file_type == "pdf":
        return list(iter_pdf_sections(path))
    return extract_text_sections(file_type=file_type, content=path)


def _bbox(box: Any) -> list[float] | None:
    if box is None:
        return None
    return [round(float(v), 1) for v in (box.x0, box.y0, box.x1, box.y1)]


def advanced_extraction(path: Path) -> dict[str, Any]:
    """Blocks, tables, and the document profile of the structured PDF engine."""
    result = extract_document(
        path,
        file_type="pdf",
        min_chars_per_page=PARAMS["min_chars_per_page"],
        max_pages=PARAMS["pdf_max_pages"],
        enable_table_extraction=True,
        enable_image_extraction=True,
    )
    pages = []
    for page in result.pages:
        pages.append(
            {
                "page_number": page.page_number,
                "char_count": page.char_count,
                "requires_ocr": page.requires_ocr,
                "width": round(page.page_width, 1),
                "height": round(page.page_height, 1),
                "text_blocks": [
                    {
                        "bbox": _bbox(b.bbox),
                        "block_type": b.block_type,
                        "chars": len(b.text),
                        "text_sha256": sha256_hex(b.text),
                    }
                    for b in page.text_blocks
                ],
                "tables": [
                    {
                        "table_index": t.table_index,
                        "rows": t.row_count,
                        "cols": t.col_count,
                        "bbox": _bbox(t.bbox),
                        "markdown": t.markdown,
                        "markdown_sha256": sha256_hex(t.markdown),
                    }
                    for t in page.table_blocks
                ],
                "image_blocks": len(page.image_blocks),
            }
        )
    return {
        "document_profile": result.document_profile.value,
        "page_count": result.page_count,
        "engine": result.extraction_engine,
        "total_text_blocks": result.total_text_blocks,
        "total_table_blocks": result.total_table_blocks,
        "total_image_blocks": result.total_image_blocks,
        "is_encrypted": result.is_encrypted,
        "pages": pages,
    }


def ocr_golden(
    path: Path, native: list[ExtractedSection], languages: str
) -> tuple[dict[str, Any], list[ExtractedSection]]:
    candidates = [s.page_number for s in native if s.char_count < PARAMS["min_chars_per_page"]]
    result = run_ocr(
        path,
        candidates,
        languages=languages,
        dpi=PARAMS["ocr_dpi"],
        max_pages=PARAMS["ocr_max_pages"],
    )
    record = {
        "languages": languages,
        "status": result.status,
        "candidate_pages": candidates,
        "avg_confidence": result.avg_confidence,
        "pages": [
            {
                "page_number": p.page_number,
                "status": p.status,
                "confidence": p.confidence,
                "char_count": len(p.text),
                "text": p.text,
            }
            for p in result.pages
        ],
    }
    merged = merge_ocr_with_sections(
        native, result, min_chars_per_page=PARAMS["min_chars_per_page"]
    )
    return record, merged


def _chunk_record(strategy: str, sections: list[ExtractedSection]) -> dict[str, Any]:
    service = ChunkingService(
        strategy=strategy,
        chunk_size_tokens=PARAMS["chunk_size_tokens"],
        chunk_overlap_tokens=PARAMS["chunk_overlap_tokens"],
        embedding_model=PARAMS["embedding_model"],
        index_version=PARAMS["index_version"],
    )
    chunks = asyncio.run(service.chunk(document_id=_DOCUMENT_ID, pages=sections))
    return {
        "chunk_count": len(chunks),
        "total_tokens": sum(c.token_count for c in chunks),
        "chunks": [
            {
                "chunk_index": c.chunk_index,
                "page_number": c.page_number,
                "token_count": c.token_count,
                "chars": len(c.text),
                "chunk_hash": compute_chunk_hash(c.text),
                "section_path": c.section_path,
                "chunk_level": c.chunk_level,
                "parent_chunk_index": c.parent_chunk_index,
            }
            for c in chunks
        ],
    }


def downstream_golden(sections: list[ExtractedSection], *, large: bool) -> dict[str, Any]:
    """Cleaning, language, DLP, tokens, and chunks of the (merged) extracted sections."""
    cleaned, stats = clean_extracted_sections(sections)
    joined = "\n".join(s.text for s in cleaned if s.text)
    encoding = tiktoken.get_encoding(PARAMS["tokenizer"])
    language = detect_language_from_text(joined)
    dlp = scan_text_for_dlp(
        joined,
        enabled=True,
        action=PARAMS["dlp_action"],
        min_findings=PARAMS["dlp_min_findings"],
    )
    out: dict[str, Any] = {
        "cleaning": asdict(stats),
        "pages": [_page_record(s, keep_text=not large) for s in cleaned],
        "full_text_sha256": sha256_hex(joined),
        "language": {"code": language.language_code, "confidence": language.confidence},
        "dlp": dlp.to_dict(),
        "token_counts": [len(encoding.encode(s.text, disallowed_special=())) for s in cleaned],
        "empty_after_cleaning": not any(s.text for s in cleaned),
        "chunks": {},
    }
    strategies = ["token_recursive", "page_aware"] if large else get_registry().known_strategies()
    if out["empty_after_cleaning"]:
        return out
    for strategy in strategies:
        try:
            out["chunks"][strategy] = _chunk_record(strategy, cleaned)
        except Exception as exc:
            out["chunks"][strategy] = {"error": _error(exc)}
    return out


def compute_golden(
    path: Path, *, file_type: str, tags: tuple[str, ...], ocr_languages: str | None
) -> dict[str, Any]:
    """All golden outputs of one file; a failing stage is recorded as an error, not raised."""
    data = path.read_bytes()
    large = "large" in tags
    golden: dict[str, Any] = {
        "name": path.name,
        "file_type": file_type,
        "size_bytes": len(data),
        "file_sha256": sha256_hex(data),
    }
    try:
        native = _native_sections(path, file_type)
        golden["extraction"] = {"pages": [_page_record(s, keep_text=not large) for s in native]}
    except Exception as exc:
        golden["extraction"] = {"error": _error(exc, path)}
        native = []
        if file_type == "pdf":
            golden["advanced"] = _guarded(lambda: advanced_extraction(path), path)
        return golden
    if file_type == "pdf":
        golden["advanced"] = _guarded(lambda: advanced_extraction(path), path)
    sections = native
    if ocr_languages is not None:
        golden["ocr"], sections = ocr_golden(path, native, ocr_languages)
    golden["downstream"] = downstream_golden(sections, large=large)
    return golden


def _guarded(call: Any, path: Path) -> dict[str, Any]:
    try:
        result: dict[str, Any] = call()
        return result
    except Exception as exc:
        return {"error": _error(exc, path)}
