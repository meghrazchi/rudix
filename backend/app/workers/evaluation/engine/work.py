"""Work step: evaluate pending items in batches (R18-02).

One delivery works on one target at a time: it prepares the target corpus (once per run, kept
in ``engine_state``), claims batches of pending items atomically, runs them (bounded
concurrency), and stops when the items are drained, the time budget is used, the run is
cancelled, or a budget or error rate limit is hit (checked before every item). The delivery
holds the run lease, so no other delivery works on the same items or index. The evaluation
index is kept until the run ends (``indexes.py``).
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from decimal import Decimal
from time import monotonic
from uuid import UUID

from opentelemetry.trace import SpanKind

from app.application.evaluations.progress import progress_due, publish_run
from app.core.config import settings
from app.core.metrics_workers import record_evaluation_question_in_flight
from app.core.tracing_context import operation_span
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.domains.evaluations.repositories.run_items import ClaimedItem, RunItemRepository
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import EvaluationQuestion
from app.workers.base_task import TransientTaskError
from app.workers.evaluation import facade
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.corpus import _build_target_index_version
from app.workers.evaluation.engine.indexes import (
    cleanup_run_indexes,
    read_state,
    record_target,
)
from app.workers.evaluation.engine.item import TargetRuntime, execute_item
from app.workers.evaluation.engine.lease import Lease, LeaseLostError
from app.workers.evaluation.engine.stops import StopReason, check_stop
from app.workers.evaluation.engine.targets import is_agent_run
from app.workers.evaluation.target import RunContext, retrieval_service_for

_control = RunControlRepository()
_items = RunItemRepository()


async def write_progress(ctx: RunContext) -> None:
    """Absolute counters and usage totals (idempotent); also the heartbeat."""
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    async with facade().SessionLocal() as session:
        counts = await _items.status_counts(session, organization_id=org, run_id=run_id)
        input_tokens, output_tokens, cost = await _items.usage_totals(
            session, organization_id=org, run_id=run_id
        )
        errored = counts.get(ItemStatus.errored.value, 0)
        await _control.write_progress(
            session,
            organization_id=org,
            run_id=run_id,
            items_total=sum(counts.values()),
            items_done=errored + counts.get(ItemStatus.scored.value, 0),
            items_errored=errored,
            usage=(input_tokens, output_tokens, Decimal(cost)),
        )
        if counts.get(ItemStatus.scored.value, 0) + errored:
            # Progress ends the "no sign of life" count that recovery keeps.
            await _control.merge_config(
                session,
                organization_id=org,
                run_id=run_id,
                patch={},
                state_patch={"recoveries": 0},
            )
        await session.commit()


async def _report_progress(ctx: RunContext) -> None:
    """The throttled ``evaluation.run`` event; counts are read only when one is due."""
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    if not progress_due(run_id):
        return
    async with facade().SessionLocal() as session:
        counts = await _items.status_counts(session, organization_id=org, run_id=run_id)
    done = counts.get(ItemStatus.scored.value, 0) + counts.get(ItemStatus.errored.value, 0)
    await publish_run(
        org, run_id, status="running", items_done=done, items_total=sum(counts.values())
    )


async def _run_one(
    ctx: RunContext,
    runtime: TargetRuntime,
    item: ClaimedItem,
    questions: dict[UUID, EvaluationQuestion],
    semaphore: asyncio.Semaphore,
    lease: Lease,
) -> StopReason | None:
    """Run one claimed item. A stop reason means the item went back to pending unrun."""
    async with semaphore:
        lease.check()
        stop = await check_stop(ctx)
        if stop is not None:
            async with facade().SessionLocal() as session:
                await _items.requeue(
                    session,
                    organization_id=ctx.owner_organization_id,
                    claims=[(item.id, item.attempt)],
                )
                await session.commit()
            return stop
        record_evaluation_question_in_flight(1)
        try:
            # One span per item (R18-08); the provider spans of the item are its children.
            with operation_span(
                "evaluation.item",
                kind=SpanKind.INTERNAL,
                attributes={
                    "rudix.organization_id": str(ctx.owner_organization_id),
                    "rudix.evaluation.run_id": ctx.evaluation_run_id,
                    "rudix.evaluation.item_id": str(item.id),
                },
            ):
                await execute_item(ctx, runtime, item, questions.get(item.question_id))
        finally:
            record_evaluation_question_in_flight(-1)
        async with facade().SessionLocal() as session:
            await _control.heartbeat(
                session, organization_id=ctx.owner_organization_id, run_id=ctx.parsed_run_id
            )
            await session.commit()
        await _report_progress(ctx)
        return None


async def _run_batch(
    ctx: RunContext,
    runtime: TargetRuntime,
    claimed: list[ClaimedItem],
    questions: dict[UUID, EvaluationQuestion],
    lease: Lease,
) -> StopReason | None:
    semaphore = asyncio.Semaphore(settings.evaluation_run_max_concurrent_items)
    results = await asyncio.gather(
        *(_run_one(ctx, runtime, item, questions, semaphore, lease) for item in claimed),
        return_exceptions=True,
    )
    failures = [result for result in results if isinstance(result, BaseException)]
    if failures:
        first = failures[0]
        for failure in failures:
            if isinstance(failure, asyncio.CancelledError | LeaseLostError):
                # The lease (or an item) went to another delivery: it releases what we left
                # running, and nothing here may touch rows it now owns.
                raise failure
        lease.check()
        # Infrastructure failure (database, broker): give the unfinished items back so the
        # retried delivery resumes them, then let the task retry.
        async with facade().SessionLocal() as session:
            await _items.requeue(
                session,
                organization_id=ctx.owner_organization_id,
                claims=[(item.id, item.attempt) for item in claimed],
            )
            await session.commit()
        raise TransientTaskError("Evaluation batch failed; the run will resume") from first
    stops = [result for result in results if isinstance(result, StopReason)]
    return stops[0] if stops else None


async def _prepare_target(
    ctx: RunContext, target_index: int, target: ChunkingComparisonTarget, lease: Lease
) -> str:
    """The target's index version, preparing the corpus the first time only."""
    f = facade()
    if is_agent_run(ctx):
        # Agent tasks use no retrieval index: nothing to prepare, nothing to clean up.
        return ""
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    key = str(target_index)
    saved = (await read_state(org, run_id)).get("targets", {}).get(key)
    if isinstance(saved, dict) and saved.get("prepared") is True:
        return str(saved["index_version"])
    if target.chunking_profile_config is not None:
        # Recorded before the re-ingest, so a worker that dies midway still gets its
        # partial index removed when the run ends.
        await record_target(
            org,
            run_id,
            key,
            {
                "index_version": _build_target_index_version(
                    evaluation_run_id=run_id, target_index=target_index
                ),
                "prepared": False,
            },
        )
    try:
        index_version, stats = await f._prepare_chunking_target_corpus_async(
            evaluation_run_id=run_id,
            target_index=target_index,
            target=target,
            document_ids=ctx.document_ids,
            request_id=ctx.request_id,
            organization_id=ctx.organization_id,
            user_id=ctx.user_id,
        )
    except BaseException:
        # A delivery that lost the lease must not delete an index the new holder may use.
        if not lease.lost:
            await cleanup_run_indexes(
                org, run_id, user_id=ctx.user_id, request_id=ctx.request_id, only_keys={key}
            )
        raise
    # Preparation can be a long stretch; a lost lease means the holder prepares it itself.
    lease.check()
    await record_target(
        org,
        run_id,
        key,
        {"index_version": index_version, "corpus_stats": asdict(stats), "prepared": True},
    )
    return index_version


async def _work_target(
    ctx: RunContext,
    *,
    target_index: int,
    target: ChunkingComparisonTarget,
    questions: dict[UUID, EvaluationQuestion],
    deadline: float,
    lease: Lease,
) -> StopReason:
    f = facade()
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    index_version = await _prepare_target(ctx, target_index, target, lease)
    runtime = TargetRuntime(
        target=target,
        index_version=index_version,
        retrieval_service=retrieval_service_for(index_version),
        # Always off the event loop, so the lease keeper keeps running during a call.
        offload_blocking=True,
        judge_semaphore=asyncio.Semaphore(settings.evaluation_judge_max_concurrency),
    )
    while True:
        lease.check()
        stop = await check_stop(ctx)
        if stop is not None:
            return stop
        if monotonic() >= deadline:
            return StopReason.time
        async with f.SessionLocal() as session:
            claimed = await _items.claim_pending(
                session,
                organization_id=org,
                run_id=run_id,
                target_index=target_index,
                limit=settings.evaluation_batch_size,
            )
            await session.commit()
        if not claimed:
            return StopReason.drained
        try:
            batch_stop = await _run_batch(ctx, runtime, claimed, questions, lease)
        finally:
            await write_progress(ctx)
        if batch_stop is not None:
            return batch_stop


async def work_run(
    ctx: RunContext,
    targets: list[ChunkingComparisonTarget],
    lease: Lease,
    *,
    deadline: float | None = None,
) -> StopReason:
    """Work through the pending items of every target, in target order."""
    limit = deadline or monotonic() + settings.evaluation_batch_time_budget_seconds
    # A run that is already cancelled, over budget or over its error rate prepares nothing.
    early = await check_stop(ctx)
    if early is not None:
        return early
    questions = {question.id: question for question in ctx.questions}
    async with facade().SessionLocal() as session:
        pending = await _items.pending_targets(
            session, organization_id=ctx.owner_organization_id, run_id=ctx.parsed_run_id
        )
    for position, target_index in enumerate(pending):
        if position > 0 and monotonic() >= limit:
            # Do not start (and re-ingest) another target in a spent slice.
            return StopReason.time
        reason = await _work_target(
            ctx,
            target_index=target_index,
            target=targets[target_index],
            questions=questions,
            deadline=limit,
            lease=lease,
        )
        if reason is not StopReason.drained:
            return reason
    return StopReason.drained


async def release_orphans(ctx: RunContext) -> None:
    """The lease holder owns every running item; those left by a dead delivery go back."""
    async with facade().SessionLocal() as session:
        await _items.release_running(
            session,
            organization_id=ctx.owner_organization_id,
            run_id=ctx.parsed_run_id,
            max_attempts=settings.evaluation_item_max_attempts,
        )
        await session.commit()
