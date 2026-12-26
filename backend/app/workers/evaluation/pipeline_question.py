"""One evaluation question through ``ChatPipeline`` (1.2.0, R12-11).

The chat-pipeline path of the evaluation worker: the question is answered by the evaluation
transport (``app.application.chat.transports.evaluation``), so rewrite, retrieval, rerank,
context packing, generation and repair, the verifier, the AI policy, and the caches run as
they do for a user. The run's ``top_k``, ``rerank``, and ``selected_document_ids`` become
the chat request; the organisation's chat profile, RAG profile, and answer template apply
(the legacy path's pinned evaluation profile and template do not). The judge still uses the
run's evaluation profile.

Tokens, provider calls, cost (rerank, repair, verifier, and every other stage included),
and the repair flag come from the run's token ledger. A refusal of the pipeline becomes a
failed question with the pipeline's safe error code only.
"""

from __future__ import annotations

from dataclasses import replace
from time import perf_counter
from typing import Any
from uuid import UUID

from fastapi import HTTPException

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.errors import ChatPipelineError
from app.application.chat.pipeline.stages._ledger import stage_costs
from app.application.chat.transports import evaluation as evaluation_transport
from app.auth.models import AuthenticatedPrincipal
from app.core.token_profile import effective_token_settings, token_profile_scope
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.chat.schemas.chat import ChatQueryRequest
from app.domains.chat.services.retrieved_chunk import RetrievedChunk as PipelineChunk
from app.domains.evaluations.services.evaluation_metrics_service import (
    EvaluationJudgeScores,
    RetrievedMetricChunk,
)
from app.workers.evaluation import facade
from app.workers.evaluation.config import EvaluationRunConfig
from app.workers.evaluation.question import (
    EvaluationQuestionComputation,
    RetrievedChunk,
    _serialize_chunk,
)

PIPELINE_CHAT = "chat"
REPAIR_STAGE = "answer_repair"


def _to_eval_chunk(chunk: PipelineChunk) -> RetrievedChunk:
    return RetrievedChunk(
        document_id=chunk.document_id,
        chunk_id=chunk.chunk_id,
        filename=chunk.filename,
        page_number=chunk.page_number,
        text=chunk.text,
        similarity_score=chunk.similarity_score,
        original_rank=chunk.original_rank,
        rerank_score=chunk.rerank_score,
        rerank_rank=chunk.rerank_rank,
        final_rank=chunk.final_rank,
    )


def _repair_applied(ctx: ChatContext) -> bool:
    """A helper-model repair, a regeneration, or the fallback parser."""
    if any(entry.stage == REPAIR_STAGE for entry in ctx.ledger.entries):
        return True
    result = ctx.generation.llm_result
    return result is not None and (result.retry_count > 0 or result.used_fallback_parser)


def _cache_hits(ctx: ChatContext) -> dict[str, bool]:
    return {
        "answer": ctx.cache.answer_hit is not None,
        "retrieval": ctx.cache.retrieval_hit,
        "rewrite": ctx.cache.rewrite_hit,
    }


async def _run_pipeline(
    *,
    question_text: str,
    principal: AuthenticatedPrincipal,
    evaluation_run_id: UUID,
    usage_user_id: UUID | None,
    config: EvaluationRunConfig,
    request_id: str | None,
) -> ChatContext:
    payload = ChatQueryRequest(
        question=question_text,
        document_ids=[str(document_id) for document_id in config.selected_document_ids],
        top_k=config.top_k,
        rerank=config.rerank,
    )
    try:
        return await evaluation_transport.run_evaluation_query(
            principal=principal,
            payload=payload,
            evaluation_run_id=evaluation_run_id,
            usage_user_id=usage_user_id,
            request_id=request_id,
            cache_mode=config.cache_mode,
            # An overridden variant's answers never reach the shared answer cache.
            store_answer=not config.setting_overrides,
            session_factory=facade().SessionLocal,
        )
    except ChatPipelineError as exc:
        # The safe code only (``document_not_found``, ``generation_failed``, ...).
        raise RuntimeError(exc.code) from exc
    except HTTPException as exc:
        raise RuntimeError("chat_pipeline_refused") from exc


async def _judge(
    *,
    config: EvaluationRunConfig,
    question_text: str,
    expected_answer: str | None,
    answer: str,
    chunks: list[RetrievedChunk],
    resolved_profile: ResolvedTaskProfile | None,
) -> tuple[EvaluationJudgeScores | None, str | None]:
    options = config.metric_options
    if not (options.faithfulness_enabled or options.answer_relevance_enabled):
        return None, None
    try:
        scores = await facade()._evaluate_with_llm_judge_async(
            model_name=options.judge_model_name or config.model_name,
            question=question_text,
            expected_answer=expected_answer,
            generated_answer=answer,
            retrieved_chunks=chunks,
            resolved_profile=resolved_profile,
        )
    except Exception as exc:
        return None, exc.__class__.__name__
    return scores, None


async def _evaluate_question_chat_pipeline_async(
    *,
    question_text: str,
    expected_answer: str | None,
    expected_document_id: UUID | None,
    expected_page_number: int | None,
    principal: AuthenticatedPrincipal,
    evaluation_run_id: UUID,
    usage_user_id: UUID | None,
    config: EvaluationRunConfig,
    request_id: str | None = None,
    resolved_profile: ResolvedTaskProfile | None = None,
) -> EvaluationQuestionComputation:
    started = perf_counter()
    ctx = await _run_pipeline(
        question_text=question_text,
        principal=principal,
        evaluation_run_id=evaluation_run_id,
        usage_user_id=usage_user_id,
        config=config,
        request_id=request_id,
    )
    gen = ctx.generation
    ver = ctx.verification
    retrieved = [_to_eval_chunk(chunk) for chunk in ctx.retrieval.retrieved_chunks]
    selected = [_to_eval_chunk(chunk) for chunk in ctx.retrieval.selected_chunks]
    not_found = gen.not_found
    citations: list[dict[str, Any]] = (
        [] if not_found else [citation.model_dump(mode="json") for citation in gen.citations]
    )
    citation_validation_score = (
        gen.citation_result.validation_score if gen.citation_result is not None else 1.0
    )
    judge_scores, judge_error = (None, None)
    if not not_found:
        judge_scores, judge_error = await _judge(
            config=config,
            question_text=question_text,
            expected_answer=expected_answer,
            answer=gen.answer,
            chunks=selected,
            resolved_profile=resolved_profile,
        )
    totals = ctx.ledger.totals()
    call_count = sum(entry.call_count for entry in ctx.ledger.entries)
    repair = _repair_applied(ctx)
    cache_hits = _cache_hits(ctx)
    latency_ms = int((perf_counter() - started) * 1000)
    citation_accuracy_score = citation_validation_score if citations else None
    metrics = facade()._evaluation_metrics_service.score_question(
        expected_document_id=expected_document_id,
        expected_page_number=expected_page_number,
        expected_answer=expected_answer,
        generated_answer=gen.answer,
        not_found=not_found,
        retrieved_chunks=[
            RetrievedMetricChunk(document_id=chunk.document_id, page_number=chunk.page_number)
            for chunk in retrieved
        ],
        selected_chunk_count=len(selected),
        citation_count=len(citations),
        citation_accuracy_score=citation_accuracy_score,
        latency_ms=latency_ms,
        cost_usd=totals.cost_usd,
        token_input_count=totals.prompt_tokens,
        token_output_count=totals.completion_tokens,
        options=config.metric_options,
        judge_scores=judge_scores,
        judge_error=judge_error,
    )
    metrics = replace(
        metrics,
        token_cached_count=totals.cached_tokens,
        llm_call_count=call_count,
        repair_applied=repair,
        cache_hits=cache_hits,
    )
    retrieval_score = metrics.retrieval_hit_rate
    if retrieval_score is None:
        retrieval_score = retrieved[0].similarity_score if retrieved else None
    # The profile and every token setting that answered: two runs that differ here are not
    # the same variant.
    with token_profile_scope(ctx.config.token_profile):
        token_settings = effective_token_settings()
    details: dict[str, Any] = {
        "status": "completed",
        "pipeline": PIPELINE_CHAT,
        "cache_mode": config.cache_mode,
        "token_profile": ctx.config.token_profile,
        "token_settings": token_settings,
        "question": question_text,
        "expected_answer": expected_answer,
        "expected_document_id": (
            str(expected_document_id) if expected_document_id is not None else None
        ),
        "expected_page_number": expected_page_number,
        "not_found": not_found,
        "confidence_score": ver.confidence_score,
        "confidence_category": ver.confidence_category,
        "citation_validation_score": citation_validation_score,
        "citation_validation_failed": ver.citation_validation_failed,
        "verification_failed": ver.verification_failed,
        "latencies_ms": {**ctx.latencies_ms, "evaluation_total": latency_ms},
        "retrieval_count": len(retrieved),
        "selected_count": len(selected),
        "rerank_applied": ctx.retrieval.rerank_applied,
        "embedding_model": ctx.retrieval.embedding_model,
        "llm_model": gen.llm_model,
        "provider_key": gen.llm_provider,
        "token_input_count": totals.prompt_tokens,
        "token_output_count": totals.completion_tokens,
        "token_cached_count": totals.cached_tokens,
        "llm_call_count": call_count,
        "repair_applied": repair,
        "cache_hits": cache_hits,
        "cost_usd": float(totals.cost_usd) if totals.cost_usd is not None else 0.0,
        "cost_estimated": totals.estimated,
        "stage_costs": stage_costs(ctx.ledger),
        "stage_degradations": list(ctx.degradations),
        "citations": citations,
        "retrieved_chunks": [_serialize_chunk(chunk) for chunk in retrieved],
        "selected_chunks": [_serialize_chunk(chunk) for chunk in selected],
        "metric_options": config.metric_options.as_dict(),
        "metrics": metrics.as_dict(),
    }
    return EvaluationQuestionComputation(
        generated_answer=gen.answer,
        retrieval_score=retrieval_score,
        faithfulness_score=metrics.faithfulness_score,
        citation_accuracy_score=metrics.citation_accuracy_score,
        answer_relevance_score=metrics.answer_relevance_score,
        metrics=metrics,
        latency_ms=latency_ms,
        details=details,
        context_chunks=tuple(selected),
    )
