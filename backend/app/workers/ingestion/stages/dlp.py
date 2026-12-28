"""dlp stage: data-loss-prevention scan of the cleaned text (R06-01).

Never persists matched content. ``quarantine`` and ``reject`` move the document to a
terminal security status (also during evaluation re-ingest, as before) and fail the run;
``warn`` records the scan result when document state is persisted.

When the clean stage ran on docproc (R15-06) its ``/v1/normalize-scan`` pass already counted
the findings over the same cleaned text (``docproc_dlp`` in its metrics, counts only): the
policy is applied to those counts and the text is not read or scanned again.

With ``data_scan_policies_v2`` on, the organization's policies that cover the document apply as
well (R19-06): the stricter action wins, so a policy never weakens the ``DLP_*`` settings.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.application.ai_security.data_scan import (
    ScanResult,
    load_document_plan,
    record_ingestion,
    scan,
)
from app.application.ai_security.gate import data_scan
from app.core.config import settings
from app.domains.ai_security.content.engine import Segment
from app.domains.ai_security.content.scan_policy import ScanPlan
from app.domains.documents.services.dlp_service import (
    DlpFinding,
    DlpScanResult,
    dlp_result_from_findings,
    scan_text_for_dlp,
)
from app.models.enums import DocumentStatus
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.errors import DocumentPipelinePermanentError
from app.workers.ingestion.offload import run_cpu
from app.workers.ingestion.pages import read_pages
from app.workers.ingestion.stages.base import StageName, StageOutcome


def _docproc_result(counts: dict[str, Any]) -> DlpScanResult:
    findings = [
        DlpFinding(category=str(item["category"]), count=int(item["count"]))
        for item in counts["findings"]
    ]
    return dlp_result_from_findings(
        findings,
        action=settings.dlp_action,  # type: ignore[arg-type]
        min_findings=settings.dlp_min_findings,
        skipped=bool(counts["skipped"]),
    )


async def _scan(ctx: StageContext) -> DlpScanResult:
    counts = ctx.metrics.get(StageName.clean_detect, {}).get("docproc_dlp")
    if counts is not None:
        return _docproc_result(counts)
    pages = await read_pages(ctx, StageName.clean_detect)
    full_text = "\n".join(str(page["text"]) for page in pages if page["text"])
    result = await run_cpu(
        scan_text_for_dlp,
        full_text,
        enabled=True,
        action=settings.dlp_action,  # type: ignore[arg-type]
        min_findings=settings.dlp_min_findings,
    )
    del full_text, pages
    return result


async def _load_policies(ctx: StageContext) -> ScanPlan | None:
    """The organization's policies for this document (R19-06); ``None``: only ``DLP_*``
    applies."""
    organization_id = UUID(ctx.organization_id)
    async with ctx.deps.SessionLocal() as session:
        if not await data_scan.enabled(session, organization_id):
            return None
        return await load_document_plan(session, organization_id, ctx.document_id)


async def _scan_with_policies(ctx: StageContext, plan: ScanPlan) -> ScanResult:
    segments = [
        Segment(text=str(page["text"]), page=page.get("page_number"))
        for page in await read_pages(ctx, StageName.clean_detect)
        if page["text"]
    ]
    scanned = await scan(
        UUID(ctx.organization_id),
        plan,
        segments,
        document_id=ctx.document_id,
        installation=await _scan(ctx) if settings.dlp_enabled else None,
        session_factory=ctx.deps.SessionLocal,
    )
    if ctx.options.persist_document_state or scanned.blocks:
        # Before the index stage, so a restricted document is never open to the assistant.
        await record_ingestion(
            UUID(ctx.organization_id),
            ctx.document_id,
            scanned,
            session_factory=ctx.deps.SessionLocal,
        )
    return scanned


async def run(ctx: StageContext) -> StageOutcome:
    plan = await _load_policies(ctx)
    if plan is None and not settings.dlp_enabled:
        return StageOutcome(metrics={"enabled": False})
    ctx.current_stage = "dlp"
    await ctx.recorder.emit_stage(
        stage="dlp",
        stage_status="started",
        config={"action": settings.dlp_action, "min_findings": settings.dlp_min_findings}
        if plan is None
        else {"policies": len(plan.policies), "detectors": len(plan.detectors)},
    )
    scanned = await _scan_with_policies(ctx, plan) if plan is not None else None
    result = scanned.dlp if scanned is not None else await _scan(ctx)
    categories = [finding.category for finding in result.findings]
    ctx.log_stage(
        "dlp",
        "completed",
        dlp_action=result.action,
        dlp_total_findings=result.total_findings,
    )
    await ctx.recorder.emit_stage(
        stage="dlp",
        stage_status="completed",
        outputs={
            "action": result.action,
            "total_findings": result.total_findings,
            "categories": categories,
        },
    )
    deps = ctx.deps
    if result.action in ("quarantine", "reject"):
        terminal_status = (
            DocumentStatus.quarantined.value
            if result.action == "quarantine"
            else DocumentStatus.blocked.value
        )
        async with deps.SessionLocal() as session:
            await deps.document_repository.update_document_dlp_result(
                session,
                document_id=ctx.document_id,
                status=terminal_status,
                dlp_scan_result=result.to_dict(),
                error_message=f"DLP policy action: {result.action}",
            )
            await session.commit()
        await deps.record_worker_audit_async(
            action=f"document.processing.dlp_{result.action}",
            resource_type="document",
            resource_id=ctx.document_id_str,
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
            request_id=ctx.request_id,
            metadata={
                "status": terminal_status,
                "total_findings": result.total_findings,
                "categories": categories,
            },
        )
        await ctx.recorder.finalize_run(
            status="failed",
            outputs={"final_status": terminal_status},
            error_message=f"DLP scan blocked document: {result.action}",
        )
        raise DocumentPipelinePermanentError(
            stage="dlp",
            code="DLP_POLICY_BLOCKED",
            category="security",
            message=f"Document blocked by DLP policy (action: {result.action})",
        )
    if result.action == "warn" and ctx.options.persist_document_state:
        async with deps.SessionLocal() as session:
            await deps.document_repository.update_document_dlp_result(
                session,
                document_id=ctx.document_id,
                status=DocumentStatus.processing.value,
                dlp_scan_result=result.to_dict(),
            )
            await session.commit()
    metrics: dict[str, Any] = {
        "enabled": True,
        "action": result.action,
        "total_findings": result.total_findings,
    }
    if scanned is not None:
        # For ``settle_ingestion`` at the end of the run.
        metrics["policies"] = scanned.fingerprint
        metrics["keep_restricted"] = scanned.keeps_away or scanned.decision.incomplete
    return StageOutcome(metrics=metrics)
