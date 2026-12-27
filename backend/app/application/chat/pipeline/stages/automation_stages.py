"""Stages of the ``automation`` transport (AU-04).

``GivenPassagesStage`` replaces retrieval when a recipe already knows which passages the
answer may use. ``AutomationPersistStage`` replaces ``PersistStage``: no chat session, no
messages, no question quota; one usage event tagged ``automation``, the token quota, and the
AI Protect activity, in one transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from time import perf_counter
from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.activity_sources import emit_chat_activity
from app.application.chat.citation_access import filter_chunks_by_cite_access
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.errors import ChatPipelineError
from app.application.chat.pipeline.stage_gates import gate_for
from app.application.chat.pipeline.stages._ledger import ledger_metadata, stage_costs
from app.application.chat.pipeline.stages.direct_answers import DirectAnswersStage
from app.application.chat.quota import record_chat_token_usage
from app.core.logging import log_query_event
from app.domains.chat.services.retrieved_chunk import RetrievedChunk, _with_original_ranks

# Usage pages group events by the part before the dot.
AUTOMATION_USAGE_EVENT = "automation.chat_completion"
AUTOMATION_USAGE_TAG = "automation"


class CaptureContextStage:
    """Hands the run context to the caller, who needs its token ledger also when a later
    stage fails or the run is cancelled."""

    name = "capture"
    runs_when_terminal = True
    optional = False

    def __init__(self, captured: list[ChatContext]) -> None:
        self._captured = captured

    async def run(self, ctx: ChatContext) -> None:
        self._captured.append(ctx)


class RefuseBlockedStage(DirectAnswersStage):
    """Only the refusal of the injection guard and the topic policy. Listing documents and
    product help are answers for people in chat, not for a fixed instruction or a search."""

    async def run(self, ctx: ChatContext) -> None:
        if ctx.config.blocked:
            await super().run(ctx)


class GivenPassagesStage:
    """Use exactly these passages, after the access filters retrieval applies."""

    name = "retrieve"
    runs_when_terminal = False
    optional = False

    def __init__(self, passages: Sequence[RetrievedChunk]) -> None:
        self._passages = list(passages)

    async def run(self, ctx: ChatContext) -> None:
        req, ret = ctx.request, ctx.retrieval
        ret.rerank_applied = False
        ret.final_top_k = ret.retrieval_top_k = max(1, len(self._passages))
        ret.retrieval_queries = [ctx.question]
        async with ctx.sessions.short() as session:
            active = await ctx.deps.source_provenance_service.filter_active_chunks(
                session, organization_id=req.organization_id, chunks=self._passages
            )
            allowed = await filter_chunks_by_cite_access(
                session,
                principal=req.principal,
                organization_id=req.organization_id,
                user_id=req.user_id,
                user_roles=req.user_roles,
                chunks=active,
            )
        ret.retrieved_chunks = _with_original_ranks(allowed)


class AutomationPersistStage:
    name = "persist"
    runs_when_terminal = True
    optional = False

    def __init__(self, *, automation_id: UUID, automation_run_id: UUID) -> None:
        self._automation_id = automation_id
        self._run_id = automation_run_id

    async def run(self, ctx: ChatContext) -> None:
        started = perf_counter()
        ctx.persist.answer_latency_ms = int((started - ctx.total_started) * 1000)
        async with ctx.sessions.write() as session:
            try:
                await self._write(ctx, session)
                await session.commit()
            except Exception as exc:
                await session.rollback()
                log_query_event(
                    event="query.failed.automation_usage",
                    organization_id=str(ctx.request.organization_id),
                    job_id=str(self._run_id),
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    error=exc.__class__.__name__,
                )
                raise ChatPipelineError(
                    code="automation_usage_failed",
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    message="Failed to record automation usage",
                ) from exc
        ctx.latencies_ms["persist"] = int((perf_counter() - started) * 1000)
        ctx.latencies_ms["total"] = int((perf_counter() - ctx.total_started) * 1000)

    async def _write(self, ctx: ChatContext, session: AsyncSession) -> None:
        req, gen = ctx.request, ctx.generation
        totals = ctx.ledger.totals()
        await ctx.deps.usage_repository.create_usage_event(
            session,
            organization_id=req.organization_id,
            user_id=req.user_id,
            event_type=AUTOMATION_USAGE_EVENT,
            model_name=gen.llm_model,
            input_tokens=totals.prompt_tokens,
            output_tokens=totals.completion_tokens,
            cost_usd=totals.cost_usd,
            provider_key=gen.llm_provider,
            task_type="automation",
            retry_count=gen.llm_retry_count,
            fallback_used=gen.llm_fallback_used,
            request_id=req.request_id,
            metadata={
                "usage_tag": AUTOMATION_USAGE_TAG,
                "automation_id": str(self._automation_id),
                "automation_run_id": str(self._run_id),
                "not_found": gen.not_found,
                "citation_count": len(gen.citations),
                "stage_costs": stage_costs(ctx.ledger),
                "token_ledger": ledger_metadata(ctx.ledger),
            },
        )
        await record_chat_token_usage(
            session,
            organization_id=req.organization_id,
            total_tokens=totals.prompt_tokens + totals.completion_tokens,
        )
        await emit_chat_activity(ctx, session, enabled=gate_for(ctx).flag("ai_security_monitoring"))
