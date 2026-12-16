"""Work step: evaluate pending items in batches (R18-02).

One delivery works on one target at a time: it prepares the target corpus, claims batches of
pending items atomically, runs them (bounded concurrency), and stops when the items are
drained, the time budget is used, the run is cancelled, or a budget or error rate limit is hit.
The evaluation index of the target is removed in a ``finally``, so cancel, failure and a time
slice all clean up; the next delivery prepares the corpus again for the items still pending.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from decimal import Decimal
from time import monotonic
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.metrics_workers import record_evaluation_question_in_flight
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
)
from app.domains.evaluations.repositories.run_items import ClaimedItem, RunItemRepository
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import EvaluationQuestion
from app.workers.base_task import TransientTaskError
from app.workers.evaluation import facade
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.corpus import _build_target_index_version, _cleanup_target_index_async
from app.workers.evaluation.engine.item import TargetRuntime, execute_item
from app.workers.evaluation.engine.stops import StopReason, cancel_requested, check_stop
from app.workers.evaluation.target import RunContext, retrieval_service_for
from app.workers.evaluation_index_cleanup import is_eval_index_version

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
        await session.commit()


async def _record_target_state(
    ctx: RunContext, *, key: str, value: dict[str, Any] | None, cleanup: dict[str, Any] | None
) -> None:
    """Store corpus stats of a target and the cleanup results for the finalize step."""
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    async with facade().SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=run_id)
        if run is None:
            return
        state = engine_state_of(run)
        targets = dict(state.get("targets") or {})
        if value is not None:
            targets[key] = value
        cleanups = list(state.get("cleanups") or [])
        if cleanup is not None:
            cleanups.append(cleanup)
        await _control.merge_config(
            session,
            organization_id=org,
            run_id=run_id,
            patch={},
            state_patch={"targets": targets, "cleanups": cleanups},
        )
        await session.commit()


async def _run_one(
    ctx: RunContext,
    runtime: TargetRuntime,
    item: ClaimedItem,
    questions: dict[UUID, EvaluationQuestion],
    semaphore: asyncio.Semaphore,
) -> bool:
    """Run one claimed item; False when the item went back to pending (a stop was seen)."""
    async with semaphore:
        if await cancel_requested(ctx):
            async with facade().SessionLocal() as session:
                await _items.requeue(session, item_ids=[item.id])
                await session.commit()
            return False
        record_evaluation_question_in_flight(1)
        try:
            await execute_item(ctx, runtime, item, questions.get(item.question_id))
        finally:
            record_evaluation_question_in_flight(-1)
        async with facade().SessionLocal() as session:
            await _control.heartbeat(
                session, organization_id=ctx.owner_organization_id, run_id=ctx.parsed_run_id
            )
            await session.commit()
        return True


async def _run_batch(
    ctx: RunContext,
    runtime: TargetRuntime,
    claimed: list[ClaimedItem],
    questions: dict[UUID, EvaluationQuestion],
) -> None:
    semaphore = asyncio.Semaphore(settings.evaluation_run_max_concurrent_items)
    results = await asyncio.gather(
        *(_run_one(ctx, runtime, item, questions, semaphore) for item in claimed),
        return_exceptions=True,
    )
    failures = [result for result in results if isinstance(result, BaseException)]
    if failures:
        # Infrastructure failure (database, broker): give the unfinished items back so the
        # retried delivery resumes them, then let the task retry.
        async with facade().SessionLocal() as session:
            await _items.requeue(session, item_ids=[item.id for item in claimed])
            await session.commit()
        first = failures[0]
        if isinstance(first, asyncio.CancelledError):
            raise first
        raise TransientTaskError("Evaluation batch failed; the run will resume") from first


async def _work_target(
    ctx: RunContext,
    *,
    target_index: int,
    target: ChunkingComparisonTarget,
    questions: dict[UUID, EvaluationQuestion],
    deadline: float,
) -> StopReason:
    f = facade()
    eval_index_version = (
        _build_target_index_version(evaluation_run_id=ctx.parsed_run_id, target_index=target_index)
        if target.chunking_profile_config is not None
        else None
    )
    prepared: str | None = None
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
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
        prepared = index_version
        await _record_target_state(
            ctx,
            key=str(target_index),
            value={"index_version": index_version, "corpus_stats": asdict(stats)},
            cleanup=None,
        )
        runtime = TargetRuntime(
            target=target,
            index_version=index_version,
            retrieval_service=retrieval_service_for(index_version),
            offload_blocking=settings.evaluation_run_max_concurrent_items > 1,
        )
        while True:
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
                await _run_batch(ctx, runtime, claimed, questions)
            finally:
                await write_progress(ctx)
    finally:
        cleanup_version = prepared or eval_index_version
        if cleanup_version is not None and is_eval_index_version(cleanup_version):
            entry = await _cleanup_target_index_async(
                organization_id=org,
                document_ids=ctx.document_ids,
                index_version=cleanup_version,
                evaluation_run_id=ctx.evaluation_run_id,
                request_id=ctx.request_id,
                user_id=ctx.user_id,
            )
            await _record_target_state(ctx, key="", value=None, cleanup=entry)


async def work_run(
    ctx: RunContext, targets: list[ChunkingComparisonTarget], *, deadline: float | None = None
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
    for target_index in pending:
        reason = await _work_target(
            ctx,
            target_index=target_index,
            target=targets[target_index],
            questions=questions,
            deadline=limit,
        )
        if reason is not StopReason.drained:
            return reason
    return StopReason.drained
