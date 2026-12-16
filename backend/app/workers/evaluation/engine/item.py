"""Execute one run item (R18-02).

The question itself runs through today's code (``target._compute_question``); this module
adds what the engine needs around it: the question snapshot check, retries with backoff for
transient errors, safe error codes, and one transaction that finishes the item and upserts its
result (so a result never exists for an item that did not finish, and a second delivery of the
same item writes the same row).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from time import perf_counter
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.logging import log_evaluation_event
from app.db.tenant_context import tenant_context_scope
from app.domains.evaluations.executors.registry import executor_for, settings_for_item
from app.domains.evaluations.executors.types import ExecutionTarget, snapshot_of
from app.domains.evaluations.metrics.item import RECORD_KEY
from app.domains.evaluations.repositories.run_items import (
    ClaimedItem,
    ResultPayload,
    RunItemRepository,
)
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import EvaluationQuestion
from app.workers.evaluation import facade
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.engine.errors import (
    ERROR_QUESTION_CHANGED,
    ERROR_REFERENCES_MISSING,
    backoff_seconds,
)
from app.workers.evaluation.engine.lease import LeaseLostError
from app.workers.evaluation.engine.metric_report import item_record
from app.workers.evaluation.engine.plan import question_hash
from app.workers.evaluation.engine.targets import is_agent_run
from app.workers.evaluation.question import EvaluationQuestionComputation
from app.workers.evaluation.target import RunContext, _failed_computation

_items = RunItemRepository()


@dataclass(frozen=True)
class TargetRuntime:
    """What items of one target share while a delivery works on it."""

    target: ChunkingComparisonTarget
    index_version: str
    retrieval_service: Any | None
    offload_blocking: bool


@dataclass(frozen=True)
class ItemOutcome:
    item_id: UUID
    scored: bool
    error_code: str | None
    attempts: int


def _safe_failure(
    ctx: RunContext, question: EvaluationQuestion, code: str, started: float
) -> EvaluationQuestionComputation:
    """A failed computation whose details carry the code, not the exception text."""
    computed = _failed_computation(ctx, question, RuntimeError(code), started)
    computed.details["error"] = code
    computed.details["error_code"] = code
    computed.details["error_type"] = code
    computed.details["metrics"] = {**computed.details["metrics"], "judge_error": code}
    return computed


def _payload(computed: EvaluationQuestionComputation) -> ResultPayload:
    metrics = computed.metrics
    return ResultPayload(
        generated_answer=computed.generated_answer or None,
        retrieval_score=computed.retrieval_score,
        faithfulness_score=computed.faithfulness_score,
        citation_accuracy_score=computed.citation_accuracy_score,
        answer_relevance_score=computed.answer_relevance_score,
        latency_ms=computed.latency_ms,
        details=computed.details,
        input_tokens=metrics.token_input_count,
        output_tokens=metrics.token_output_count,
        cost_usd=metrics.cost_usd,
    )


async def _compute_with_retries(
    ctx: RunContext,
    runtime: TargetRuntime,
    item: ClaimedItem,
    question: EvaluationQuestion,
    started: float,
) -> tuple[EvaluationQuestionComputation, str | None, int]:
    """Returns the computation, the error code (None when scored) and the attempt count."""
    f = facade()
    attempt = item.attempt
    max_attempts = settings.evaluation_item_max_attempts
    executor = executor_for(ctx, runtime.index_version)
    target = ExecutionTarget(
        label=runtime.target.label,
        index_version=runtime.index_version,
        retrieval_service=runtime.retrieval_service,
        offload_blocking=runtime.offload_blocking,
    )
    snapshot = snapshot_of(question)
    exec_settings = settings_for_item(ctx, trial=item.trial)
    while True:
        # The run task is not bound to a tenant; baseline targets must embed and search
        # with the organization's own index (R11-08).
        with tenant_context_scope(ctx.owner_organization_id):
            result = await executor.execute(ctx, snapshot, target, exec_settings)
        if result.computation is not None and result.error is None:
            return result.computation, None, attempt
        classified = result.error
        assert classified is not None
        log_evaluation_event(
            event="evaluation.question.failed",
            organization_id=ctx.log_organization_id,
            user_id=ctx.user_id,
            job_id=ctx.evaluation_run_id,
            request_id=ctx.request_id,
            question_id=str(question.id),
            error=classified.code,
            attempt=attempt,
        )
        if not classified.transient or attempt >= max_attempts:
            return (
                _safe_failure(ctx, question, classified.code, started),
                classified.code,
                attempt,
            )
        await asyncio.sleep(backoff_seconds(attempt, retry_after=classified.retry_after_seconds))
        async with f.SessionLocal() as session:
            bumped = await _items.bump_attempt(
                session,
                organization_id=ctx.owner_organization_id,
                item_id=item.id,
                attempt=attempt,
            )
            await session.commit()
        if bumped is None:
            # Another delivery owns the item now: this one no longer has the run.
            raise LeaseLostError(str(item.id)) from None
        attempt = bumped
        item.attempt = bumped


async def _skip_reference_missing(
    org: UUID, item: ClaimedItem, attempts: int, started: float
) -> ItemOutcome:
    async with facade().SessionLocal() as session:
        await _items.finish(
            session,
            organization_id=org,
            item_id=item.id,
            attempt=attempts,
            status=ItemStatus.skipped,
            error_code=ERROR_REFERENCES_MISSING,
            duration_ms=int((perf_counter() - started) * 1000),
        )
        await session.commit()
    return ItemOutcome(item.id, False, ERROR_REFERENCES_MISSING, attempts)


async def execute_item(
    ctx: RunContext,
    runtime: TargetRuntime,
    item: ClaimedItem,
    question: EvaluationQuestion | None,
) -> ItemOutcome:
    f = facade()
    started = perf_counter()
    org = ctx.owner_organization_id
    error_code: str | None
    attempts = item.attempt
    if question is None or question_hash(question) != item.question_hash:
        # The question was deleted or edited after the plan: the item measured nothing.
        if question is None:
            async with f.SessionLocal() as session:
                await _items.finish(
                    session,
                    organization_id=org,
                    item_id=item.id,
                    attempt=attempts,
                    status=ItemStatus.errored,
                    error_code=ERROR_QUESTION_CHANGED,
                )
                await session.commit()
            return ItemOutcome(item.id, False, ERROR_QUESTION_CHANGED, attempts)
        computed = _safe_failure(ctx, question, ERROR_QUESTION_CHANGED, started)
        error_code = ERROR_QUESTION_CHANGED
    elif question.id in ctx.reference_missing_ids:
        # R18-04: the expected document is gone or has a newer version. The item measures
        # nothing about the system, so it is neither scored nor counted as a miss or error.
        return await _skip_reference_missing(org, item, attempts, started)
    else:
        computed, error_code, attempts = await _compute_with_retries(
            ctx, runtime, item, question, started
        )
        if error_code is None and not is_agent_run(ctx):
            # R18-05: the metric record is stored with the result; the summary is built from it.
            computed.details[RECORD_KEY] = item_record(
                question,
                answer=computed.generated_answer or "",
                details=computed.details,
                latency_ms=computed.latency_ms,
                index_version=runtime.index_version,
            )
        if error_code is None:
            log_evaluation_event(
                event="evaluation.question.completed",
                organization_id=ctx.log_organization_id,
                user_id=ctx.user_id,
                job_id=ctx.evaluation_run_id,
                request_id=ctx.request_id,
                question_id=str(question.id),
                not_found=computed.details.get("not_found"),
            )
    target = runtime.target
    computed.details["chunking_target"] = {
        "label": target.label,
        "chunking_strategy": target.chunking_strategy,
        "chunking_profile_id": target.chunking_profile_id,
        "profile_version": target.profile_version,
        "profile_source": target.profile_source,
        "index_version": runtime.index_version,
    }
    computed.details["attempts"] = attempts
    computed.details["trial"] = item.trial
    status = ItemStatus.scored if error_code is None else ItemStatus.errored
    async with f.SessionLocal() as session:
        try:
            finished = await _items.finish(
                session,
                organization_id=org,
                item_id=item.id,
                attempt=attempts,
                status=status,
                error_code=error_code,
                duration_ms=int((perf_counter() - started) * 1000),
            )
            if finished:
                await _items.upsert_result(
                    session,
                    organization_id=org,
                    run_id=ctx.parsed_run_id,
                    item=item,
                    payload=_payload(computed),
                )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
    return ItemOutcome(item.id, error_code is None, error_code, attempts)
