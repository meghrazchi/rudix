"""Final stage of an evaluation run through the chat pipeline (1.2.0, R12-11).

Replaces stage 10 (``PersistStage``) for the evaluation transport: no chat session, no chat
messages, no citations rows, no AI-policy evaluation log, no question or token quota, no
chat token metrics, and no chat trace. The only write is one usage event tagged
``evaluation`` (``event_type`` ``evaluation.chat_completion``, so the usage dashboard
groups it under the ``evaluation`` feature area and the chat stage-cost chart, which reads
``chat.completion`` rows only, never counts it). It carries the run's token ledger, which
the evaluation worker also reads from the context.

A warm evaluation run stores a qualifying answer in the answer cache, as a chat run does
(a cold run's store is a no-op: the result caches are bypassed). The answer's timestamp is
the time the run finished; no chat message row exists. A run with ``setting_overrides``
never stores an answer: not every overridable setting is part of the answer cache key, so
an answer of an experimental variant could otherwise be served to chat users.
"""

from __future__ import annotations

from datetime import UTC, datetime
from time import perf_counter
from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.errors import ChatPipelineError
from app.application.chat.pipeline.stages._ledger import ledger_metadata, stage_costs
from app.application.chat.pipeline.stages.answer_cache import store_answer_in_cache
from app.core.logging import log_query_event
from app.domains.evaluations.services.evaluation_usage import EVALUATION_CHAT_COMPLETION_EVENT
from app.models.chat import ChatMessage
from app.models.enums import ChatRole

EVALUATION_USAGE_EVENT = EVALUATION_CHAT_COMPLETION_EVENT
EVALUATION_USAGE_TAG = "evaluation"


class EvaluationPersistStage:
    name = "persist"
    runs_when_terminal = True
    optional = False

    def __init__(
        self,
        *,
        evaluation_run_id: UUID,
        usage_user_id: UUID | None,
        store_answer: bool = True,
    ) -> None:
        self._evaluation_run_id = evaluation_run_id
        # ``None`` when the run has no user (a service account started it).
        self._usage_user_id = usage_user_id
        # ``False`` when the run has setting overrides: its answers stay out of the cache.
        self._store_answer = store_answer

    async def run(self, ctx: ChatContext) -> None:
        ret = ctx.retrieval
        out = ctx.persist
        out.answer_latency_ms = int((perf_counter() - ctx.total_started) * 1000)
        out.rerank_diagnostics = (
            ret.rerank_result.diagnostics if ret.rerank_result is not None else None
        )
        persist_started = perf_counter()
        async with ctx.sessions.write() as db_session:
            try:
                await self._write_usage(ctx, db_session)
                await db_session.commit()
            except Exception as exc:
                await db_session.rollback()
                log_query_event(
                    event="query.failed.evaluation_usage",
                    organization_id=str(ctx.request.organization_id),
                    job_id=str(self._evaluation_run_id),
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    error=exc.__class__.__name__,
                )
                raise ChatPipelineError(
                    code="evaluation_usage_failed",
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    message="Failed to record evaluation usage",
                ) from exc
        ctx.latencies_ms["persist"] = int((perf_counter() - persist_started) * 1000)
        # A transient message: the answer cache keeps the time the answer was generated.
        out.assistant_message = ChatMessage(
            id=ctx.ids.assistant_message_id,
            chat_session_id=ctx.ids.chat_session_id,
            role=ChatRole.assistant.value,
            content=ctx.generation.answer,
            created_at=datetime.now(UTC),
        )
        if self._store_answer:
            await store_answer_in_cache(ctx)
        ctx.latencies_ms["total"] = int((perf_counter() - ctx.total_started) * 1000)

    async def _write_usage(self, ctx: ChatContext, db_session: AsyncSession) -> None:
        req = ctx.request
        gen = ctx.generation
        totals = ctx.ledger.totals()
        await ctx.deps.usage_repository.create_usage_event(
            db_session,
            organization_id=req.organization_id,
            user_id=self._usage_user_id,
            event_type=EVALUATION_USAGE_EVENT,
            model_name=gen.llm_model,
            input_tokens=totals.prompt_tokens,
            output_tokens=totals.completion_tokens,
            cost_usd=totals.cost_usd,
            provider_key=gen.llm_provider,
            task_type="evaluation",
            retry_count=gen.llm_retry_count,
            fallback_used=gen.llm_fallback_used,
            request_id=req.request_id,
            metadata={
                "usage_tag": EVALUATION_USAGE_TAG,
                "evaluation_run_id": str(self._evaluation_run_id),
                "not_found": gen.not_found,
                "citation_count": len(gen.citations),
                "stage_costs": stage_costs(ctx.ledger),
                "token_ledger": ledger_metadata(ctx.ledger),
            },
        )
