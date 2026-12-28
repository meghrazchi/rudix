"""clean_detect stage: text cleaning and language detection (R06-01).

Reads the extract pages, writes cleaned pages as artifact parts, and keeps the cleaning
statistics in the stage metrics so ``TextCleaningStats`` can be rebuilt on resume.

On the docproc engine (R15-06, ``INGEST_CLEAN_ENGINE=rust``) one ``/v1/normalize-scan`` call
cleans the pages and detects the language and DLP findings in the same pass: the language
replaces the Python detection here, and the finding counts are kept in the stage metrics
(``docproc_dlp``, counts only) for the dlp stage, which then applies its policy without
scanning the text again.
"""

from __future__ import annotations

from dataclasses import asdict, fields
from typing import Any

from app.domains.documents.services.dlp_service import scan_text_for_dlp
from app.domains.documents.services.language_detection_service import (
    LanguageDetectionResult,
)
from app.domains.documents.services.language_detection_service import (
    confidence_bucket as _language_confidence_bucket,
)
from app.domains.documents.services.language_detection_service import (
    detect_language_from_text as _detect_language_from_text,
)
from app.domains.documents.services.text_normalization import (
    TextCleaningStats,
    clean_extracted_sections,
)
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.docproc_text import (
    CleanOutcome,
    convert_scan_manifest,
    scan_manifest_fingerprint,
    stage_input,
)
from app.workers.ingestion.documents import load_document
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
from app.workers.ingestion.pages import (
    carried_fields,
    page_record,
    read_pages,
    to_sections,
    write_pages,
)
from app.workers.ingestion.stages.base import StageName, StageOutcome


def cleaning_stats_from_metrics(metrics: dict[str, Any]) -> TextCleaningStats:
    values = metrics.get("cleaning", {})
    names = {item.name for item in fields(TextCleaningStats)}
    return TextCleaningStats(**{key: int(value) for key, value in values.items() if key in names})


def _joined(sections: list[Any]) -> str:
    """The cleaned text language detection and DLP read (non-empty pages, ``\n``)."""
    return "\n".join(s.text for s in sections if s.text)


def clean_fingerprint(result: CleanOutcome) -> Fingerprint:
    """Page and character counts, DLP finding total, and hashes of page numbers, cleaned
    texts, statistics, language, and DLP counts (R15-03; language and DLP from R15-06, as
    ``/v1/normalize-scan`` returns them in the same pass)."""
    cleaned = result.sections
    joined = _joined(cleaned)
    language = result.language or _detect_language_from_text(joined)
    findings = result.dlp_findings
    if findings is None:
        findings = scan_text_for_dlp(joined, enabled=True, action="warn", min_findings=1).findings
    return Fingerprint(
        counts={
            "pages": len(cleaned),
            "chars": sum(len(s.text) for s in cleaned),
            "dlp_findings": sum(f.count for f in findings),
        },
        hashes={
            "page_numbers": sequence_hash(s.page_number for s in cleaned),
            "text": sequence_hash(s.text for s in cleaned),
            "stats": sequence_hash(getattr(result.stats, f.name) for f in fields(result.stats)),
            "language": sequence_hash([language.language_code or "", f"{language.confidence:.3f}"]),
            "dlp": sequence_hash(f"{f.category}:{f.count}" for f in findings),
        },
    )


def _rust_call(
    ctx: StageContext, document: Any, sections: list[Any]
) -> RustCall[CleanOutcome] | None:
    """The ``/v1/normalize-scan`` job over the staged extract pages (R15-06)."""
    job = build_job(
        ctx,
        document,
        EngineStage.clean,
        options={"language": True, "dlp": True},
        staged_input=True,
    )
    if job is None:
        return None
    result_key = str(job.options["result_key"])
    bucket = document.storage_bucket
    pages = [(section.page_number, section.text) for section in sections]

    async def prepare() -> None:
        await stage_input(pages, bucket=bucket, object_key=job.object_key)

    async def convert(manifest: dict[str, Any]) -> CleanOutcome:
        return await convert_scan_manifest(
            manifest,
            bucket=bucket,
            result_key=result_key,
            page_numbers=[number for number, _text in pages],
        )

    return RustCall[CleanOutcome](
        job=job, convert=convert, fingerprint=scan_manifest_fingerprint, prepare=prepare
    )


async def run(ctx: StageContext) -> StageOutcome:
    pages = await read_pages(ctx, StageName.extract)
    sections = to_sections(pages)
    document = await load_document(ctx)

    async def python() -> CleanOutcome:
        cleaned, stats = await run_cpu(clean_extracted_sections, sections)
        return CleanOutcome(sections=cleaned, stats=stats)

    # The cleaning input lives in stage artifacts (PostgreSQL); the docproc job stages it in
    # object storage first (R15-06).
    outcome = await run_with_engine(
        ctx,
        EngineStage.clean,
        python=python,
        rust=lambda: _rust_call(ctx, document, sections),
        fingerprint=clean_fingerprint,
    )
    cleaned, stats = outcome.sections, outcome.stats
    if not any(section.text for section in cleaned):
        raise DocumentPipelinePermanentError(
            stage="clean",
            code="EMPTY_AFTER_CLEANING",
            category="validation",
            message="extracted document contains no text after cleaning",
        )
    language = await _detect_language(ctx, document, cleaned, outcome.language)
    parts = await write_pages(
        ctx,
        StageName.clean_detect,
        [
            page_record(section, **carried_fields(page))
            for section, page in zip(cleaned, pages, strict=True)
        ],
    )
    metrics: dict[str, Any] = {
        "page_count": len(cleaned),
        "artifact_parts": parts,
        "cleaning": asdict(stats),
        "language": language,
    }
    if outcome.dlp_findings is not None:
        metrics["docproc_dlp"] = {
            "findings": [asdict(finding) for finding in outcome.dlp_findings],
            "skipped": outcome.dlp_skipped,
        }
    return StageOutcome(metrics=metrics)


async def _detect_language(
    ctx: StageContext,
    document: Any,
    cleaned: list[Any],
    detected: LanguageDetectionResult | None = None,
) -> str | None:
    """Detect on cleaned text unless an admin override is set (F230). ``detected`` is the
    docproc result of the same text (R15-06), used instead of detecting again."""
    if document.language_source == "admin_override":
        return document.language
    ctx.current_stage = "detect_language"
    result = detected or await run_cpu(_detect_language_from_text, _joined(cleaned))
    if result.language_code is None and document.language_source == "upload_provided":
        return document.language
    language = result.language_code or document.language
    source = (
        "upload_provided"
        if document.language_source == "upload_provided" and document.language is not None
        else "auto_detected"
    )
    deps = ctx.deps
    async with deps.SessionLocal() as session:
        await deps.document_repository.update_document_language(
            session,
            document_id=ctx.document_id,
            language=language,
            language_confidence=result.confidence if result.language_code is not None else None,
            language_source=source,
        )
        await session.commit()
    bucket = _language_confidence_bucket(result.confidence)
    ctx.log_stage(
        "detect_language",
        "completed",
        language_code=language,
        language_source=source,
        confidence_bucket=bucket,
    )
    await ctx.recorder.emit_stage(
        stage="detect_language",
        stage_status="completed",
        outputs={"language_code": language, "language_source": source, "confidence_bucket": bucket},
    )
    return language
