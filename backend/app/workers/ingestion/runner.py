"""Inline stage runner: runs the stages of one run in order and skips finished ones (R06-01).

For each stage: skip it when its row is completed (and the artifacts later stages still need
are present), otherwise lease the row, run the stage, and mark it completed or failed.
``Exception`` and the cancellation that ``run_async`` issues after a time-limit signal
are handled; any other ``BaseException`` (worker shutdown, a killed process in
tests) leaves the row ``running`` so the next delivery with the same run id resumes it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence

from app.core.document_errors import details_from_exception
from app.core.logging import get_logger
from app.core.metrics_workers import record_ingest_stage
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.errors import DocumentPipelineTransientError
from app.workers.ingestion.heartbeat import heartbeat_document
from app.workers.ingestion.indexing_metrics import observe_stage
from app.workers.ingestion.recorder import PIPELINE_RUN_KEY
from app.workers.ingestion.stages.base import ARTIFACT_CONSUMERS, Stage, StageName
from app.workers.ingestion.store import COMPLETED, StageRecord

logger = get_logger("worker.ingestion")


async def artifacts_missing(
    ctx: StageContext,
    stage: StageName,
    records: dict[str, StageRecord],
    planned: set[str],
) -> bool:
    consumers = [name for name in ARTIFACT_CONSUMERS.get(stage, ()) if name in planned]
    if all(records.get(name) and records[name].status == COMPLETED for name in consumers):
        return False
    expected = int(records[stage].metrics.get("artifact_parts", 0))
    if expected == 0:
        return False
    return len(await ctx.store.artifact_parts(stage)) < expected


async def run_leased(ctx: StageContext, stage: Stage, leased: StageRecord) -> StageRecord:
    """Run one leased stage and mark its row completed, or failed on an ``Exception``.

    Shared by the inline runner and the chain's stage tasks (R06-01 part 2). The document
    heartbeat is refreshed first. The extract stage keeps the pipeline-explorer run id in
    its metrics so later stage tasks append to the same run.
    """
    await heartbeat_document(ctx)
    pipeline_run_id = getattr(ctx.recorder, "run_id", None)
    if stage.name == StageName.extract and pipeline_run_id is not None:
        if leased.metrics.get(PIPELINE_RUN_KEY) != str(pipeline_run_id):
            await ctx.store.merge_metrics(stage.name, {PIPELINE_RUN_KEY: str(pipeline_run_id)})
    started = time.monotonic()
    try:
        outcome = await stage.run(ctx)
    except (Exception, asyncio.CancelledError) as exc:
        if isinstance(exc, Exception):
            code = str(details_from_exception(exc).get("code", type(exc).__name__))[:64]
        else:
            # Cancelled by run_async after a signal-delivered time limit (R15-01).
            code = "TASK_INTERRUPTED"
        try:
            await ctx.store.mark_failed(stage.name, error_code=code)
        except Exception:
            logger.warning(
                "ingestion.stage.mark_failed_error",
                stage=stage.name,
                document_id=ctx.document_id_str,
                run_id=ctx.run_id,
            )
        record_ingest_stage(stage.name, "failed", time.monotonic() - started)
        logger.info(
            "ingestion.stage.failed",
            stage=stage.name,
            document_id=ctx.document_id_str,
            organization_id=ctx.organization_id,
            run_id=ctx.run_id,
            attempt=leased.attempt,
            error_code=code,
        )
        raise
    if stage.name == StageName.extract and pipeline_run_id is not None:
        outcome.metrics = {**outcome.metrics, PIPELINE_RUN_KEY: str(pipeline_run_id)}
    if not outcome.marked:
        await ctx.store.mark_completed(
            stage.name, metrics=outcome.metrics, artifact_ref=outcome.artifact_ref
        )
    ctx.metrics[stage.name] = dict(outcome.metrics)
    elapsed = time.monotonic() - started
    record_ingest_stage(stage.name, "completed", elapsed)
    observe_stage(stage=str(stage.name), file_type=ctx.file_type, seconds=elapsed)
    logger.info(
        "ingestion.stage.completed",
        stage=stage.name,
        document_id=ctx.document_id_str,
        organization_id=ctx.organization_id,
        run_id=ctx.run_id,
        attempt=leased.attempt,
        duration_ms=int(elapsed * 1000),
    )
    return StageRecord(
        stage=stage.name, status=COMPLETED, attempt=leased.attempt, metrics=outcome.metrics
    )


async def run_inline(ctx: StageContext, stages: Sequence[Stage]) -> dict[str, StageRecord]:
    records = await ctx.store.load()
    for name, record in records.items():
        if record.status == COMPLETED:
            ctx.metrics[name] = dict(record.metrics)

    planned = {stage.name for stage in stages}
    for stage in stages:
        record = records.get(stage.name)
        if record is not None and record.status == COMPLETED:
            if not await artifacts_missing(ctx, stage.name, records, planned):
                if stage.on_skip is not None:
                    await stage.on_skip(ctx, dict(record.metrics))
                record_ingest_stage(stage.name, "skipped", 0.0)
                logger.info(
                    "ingestion.stage.skipped",
                    stage=stage.name,
                    document_id=ctx.document_id_str,
                    organization_id=ctx.organization_id,
                    run_id=ctx.run_id,
                )
                continue
            await ctx.store.reset(stage.name)
            ctx.metrics.pop(stage.name, None)

        leased = await ctx.store.lease(stage.name, owner=ctx.owner)
        if leased is None:
            raise DocumentPipelineTransientError(
                stage=stage.name,
                code="STAGE_LEASE_HELD",
                category="infrastructure",
                message=f"stage {stage.name} is running in another task",
            )
        records[stage.name] = await run_leased(ctx, stage, leased)
    return records
