"""OCR step of the extract stage, with OCR quality persistence (F299; R06-01)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.domains.documents.services.ocr_service import choose_recognizer
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.docproc_ocr import convert_ocr_manifest, ocr_manifest_fingerprint
from app.workers.ingestion.engines import (
    EngineStage,
    Fingerprint,
    RustCall,
    build_job,
    run_with_engine,
    sequence_hash,
)
from app.workers.ingestion.errors import DocumentPipelinePermanentError
from app.workers.ingestion.offload import run_cpu


def ocr_fingerprint(result: Any) -> Fingerprint:
    """Page counts and hashes of page numbers, statuses, and page texts (R15-03)."""
    pages = list(result.pages)
    return Fingerprint(
        counts={
            "pages": len(pages),
            "pages_completed": sum(1 for p in pages if p.status == "completed"),
            "pages_failed": sum(1 for p in pages if p.status == "failed"),
        },
        hashes={
            "page_numbers": sequence_hash(p.page_number for p in pages),
            "statuses": sequence_hash(p.status for p in pages),
            "text": sequence_hash(p.text for p in pages),
        },
    )


def _rust_call(ctx: StageContext, document: Any, detection: Any, languages: str) -> Any:
    """The ``/v1/ocr`` job; the manifest is read back through the result object (R15-04)."""
    job = build_job(
        ctx,
        document,
        EngineStage.ocr,
        options={
            "pages": list(detection.ocr_candidate_pages),
            "languages": languages,
            "dpi": settings.ocr_image_dpi,
            "max_pages": settings.ocr_max_pages,
            "page_timeout_ms": settings.ocr_page_timeout_seconds * 1000,
        },
    )
    if job is None:
        return None
    result_key = str(job.options["result_key"])

    async def convert(manifest: dict[str, Any]) -> Any:
        return await convert_ocr_manifest(
            manifest, bucket=document.storage_bucket, result_key=result_key
        )

    return RustCall[Any](job=job, convert=convert, fingerprint=ocr_manifest_fingerprint)


def _page_confidence(page: Any) -> dict[str, Any]:
    entry = {"page_number": page.page_number, "status": page.status, "confidence": page.confidence}
    tesseract = getattr(page, "tesseract_confidence", None)
    if tesseract is not None:
        entry["tesseract_confidence"] = tesseract
    return entry


async def _call(
    ocr_fn: Any, document: Any, content: bytes | Path, pages: list[int], languages: str,
    *, pictures: bool = False,
) -> Any:  # fmt: skip
    cancelled = threading.Event()
    try:
        return await run_cpu(
            ocr_fn,
            content,
            pages,
            languages=languages,
            dpi=settings.ocr_image_dpi,
            page_timeout_seconds=settings.ocr_page_timeout_seconds,
            max_pages=settings.ocr_max_pages,
            cancelled=cancelled,
            recognizer=choose_recognizer(settings.ocr_recognizer),
            fixed_languages=bool(document.ocr_languages_override),
            pictures=pictures,
        )
    finally:
        # A cancelled stage leaves the thread behind; it stops after the current page.
        cancelled.set()


async def read_pictures_step(
    ctx: StageContext, document: Any, content: Path, pages: list[int], languages: str,
    *, ocr_fn: Any,
) -> Any:  # fmt: skip
    """Reads pictures beside a text layer. A picture that cannot be read never fails the
    document and does not change its OCR quality: the page keeps its text layer."""
    result = await _call(ocr_fn, document, content, pages, languages, pictures=True)
    ctx.log_stage(
        "ocr_pictures",
        "completed",
        ocr_pages_processed=len(result.pages),
        ocr_pictures_with_text=sum(len(page.pictures) for page in result.pages),
        ocr_duration_ms=result.duration_ms,
    )
    return result


async def run_ocr_step(
    ctx: StageContext,
    document: Any,
    content: bytes | Path,
    detection: Any,
    languages: str,
    *,
    ocr_fn: Any,
) -> Any:
    await ctx.recorder.emit_stage(
        stage="ocr",
        stage_status="started",
        config={
            "languages": languages,
            "dpi": settings.ocr_image_dpi,
            "max_pages": settings.ocr_max_pages,
            "page_timeout_seconds": settings.ocr_page_timeout_seconds,
            "language_source": (
                "override"
                if document.ocr_languages_override
                else ("document_language" if document.language else "system_default")
            ),
        },
    )

    candidates = detection.ocr_candidate_pages

    async def python() -> Any:
        return await _call(ocr_fn, document, content, candidates, languages)

    try:
        result = await run_with_engine(
            ctx,
            EngineStage.ocr,
            python=python,
            rust=lambda: _rust_call(ctx, document, detection, languages),
            fingerprint=ocr_fingerprint,
        )
    except RuntimeError as exc:
        raise DocumentPipelinePermanentError(
            stage="ocr",
            code="OCR_DEPENDENCIES_MISSING",
            category="infrastructure",
            message=str(exc),
        ) from exc

    completed = sum(1 for p in result.pages if p.status == "completed")
    failed = sum(1 for p in result.pages if p.status == "failed")
    stage_status = "failed" if result.status == "failed" else "completed"
    warnings = [p.warning for p in result.pages if p.warning]
    skipped = len(candidates) - settings.ocr_max_pages
    if skipped > 0:
        warnings.append(f"{skipped} pages without text were not recognized (OCR_MAX_PAGES)")
    snapshot = {
        "status": result.status,
        "mode": detection.mode,
        "languages": result.languages,
        "effective_languages_string": languages,
        "pages_processed": len(result.pages),
        "pages_completed": completed,
        "pages_failed": failed,
        "duration_ms": result.duration_ms,
        "avg_confidence": result.avg_confidence,
        "page_confidences": [_page_confidence(p) for p in result.pages],
        "warnings": warnings,
    }
    # Tesseract's own word confidence; for the PyMuPDF engine, which has none, the value
    # above is an estimate from the number of characters.
    avg_tesseract = getattr(result, "avg_tesseract_confidence", None)
    if avg_tesseract is not None:
        snapshot["avg_tesseract_confidence"] = avg_tesseract
    await ctx.recorder.emit_stage(
        stage="ocr",
        stage_status=stage_status,
        outputs={
            "status": result.status,
            "mode": detection.mode,
            "languages": result.languages,
            "pages_processed": len(result.pages),
            "pages_completed": completed,
            "pages_failed": failed,
            "duration_ms": result.duration_ms,
            "avg_confidence": result.avg_confidence,
            "warnings": warnings,
        },
    )
    ctx.log_stage(
        "ocr",
        stage_status,
        ocr_status=result.status,
        ocr_pages_processed=len(result.pages),
        ocr_duration_ms=result.duration_ms,
        ocr_avg_confidence=result.avg_confidence,
        ocr_languages=result.languages,
    )
    await _persist_quality(ctx, document, result, snapshot)
    return result


async def _persist_quality(
    ctx: StageContext, document: Any, result: Any, snapshot: dict[str, Any]
) -> None:
    deps = ctx.deps
    quality_status = deps.ocr_quality_service.classify(
        avg_confidence=result.avg_confidence,
        ocr_status=result.status,
        ocr_applied=True,
        file_type=document.file_type,
    )
    async with deps.SessionLocal() as session:
        await deps.document_repository.update_document_ocr_quality(
            session,
            document_id=ctx.document_id,
            ocr_quality_snapshot=snapshot,
            ocr_quality_status=quality_status,
            ocr_avg_confidence=result.avg_confidence,
        )
        # Per-page OCR confidence for retrieval downranking.
        confidences = {
            p.page_number: p.confidence
            for p in result.pages
            if p.status == "completed" and p.confidence is not None
        }
        if confidences:
            await deps.document_repository.update_document_pages_ocr_confidence_bulk(
                session, document_id=ctx.document_id, page_confidences=confidences
            )
        await session.commit()
    deps.log_document_event(
        event="document.ocr_quality.classified",
        document_id=ctx.document_id_str,
        organization_id=ctx.organization_id,
        ocr_quality_status=quality_status,
        ocr_avg_confidence=result.avg_confidence,
    )
