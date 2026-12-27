"""Stage 7: rerank, context packing, the not-found decision, related-document expansion
(R14-09), parent context, and source conflict detection (R05-01)."""

from collections.abc import Awaitable
from time import perf_counter

from app.application.chat.pipeline.adaptive_depth import conflict_detection_should_run
from app.application.chat.pipeline.aux_profile import aux_profile
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.controls import (
    _build_conflict_detection_chunks,
    _rerank_chunks,
)
from app.application.chat.pipeline.events import ChatEvent, plural
from app.application.chat.pipeline.stage_gates import gate_for
from app.application.chat.pipeline.stages._ledger import record_aux_usage, record_rerank_usage
from app.application.chat.pipeline.stages._packing import (
    apply_context_injection_scan,
    apply_context_packing,
    apply_parent_context_expansion,
    drop_repeated_evidence,
)
from app.application.chat.pipeline.stages._related_expansion import (
    apply_related_document_expansion,
)
from app.application.chat.pipeline.stages._retrieval_quality import not_found_threshold
from app.application.chat.pipeline.stages._topics import topic_blocks_context
from app.application.chat.pipeline.stages.policies import record_stage_degradation, run_with_budget
from app.core.config import settings
from app.core.logging import log_query_event
from app.domains.chat.services.confidence_calibration import (
    _compute_freshness_multiplier,
    _to_confidence_signals,
)
from app.domains.chat.services.rerank_service import RerankResult
from app.domains.chat.services.retrieved_chunk import RetrievedChunk


class RerankPackStage:
    name = "rerank_pack"
    runs_when_terminal = False
    optional = False

    async def run(self, ctx: ChatContext) -> None:
        ret = ctx.retrieval
        if ret.rerank_applied:
            await ctx.emit(ChatEvent(type="rerank.started"))
            await ctx.emit_step("reranking_evidence", "Ranking evidence by relevance", "running")
        else:
            await ctx.emit_step("reranking_evidence", "Ranking evidence by relevance", "skipped")
        rerank_started = perf_counter()
        degraded = await self._rerank(ctx)
        ctx.latencies_ms["rerank"] = int((perf_counter() - rerank_started) * 1000)
        record_rerank_usage(
            ctx, ret.rerank_result.diagnostics if ret.rerank_result is not None else None
        )
        if degraded:
            await ctx.emit(
                ChatEvent(
                    type="rerank.completed",
                    payload={"selected_count": len(ret.selected_chunks)},
                )
            )
            await ctx.emit_step(
                "reranking_evidence",
                "Ranking evidence by relevance",
                "warning",
                detail="Kept retrieval order (time budget reached)",
                duration_ms=ctx.latencies_ms["rerank"],
            )
        elif ret.rerank_applied:
            await ctx.emit(
                ChatEvent(
                    type="rerank.completed",
                    payload={"selected_count": len(ret.selected_chunks)},
                )
            )
            await ctx.emit_step(
                "reranking_evidence",
                "Ranking evidence by relevance",
                "success",
                detail=f"Selected {plural(len(ret.selected_chunks), 'top source')}",
                duration_ms=ctx.latencies_ms["rerank"],
            )

        apply_context_injection_scan(ctx)
        drop_repeated_evidence(ctx)
        apply_context_packing(ctx)
        self._decide_not_found(ctx)
        # R14-09: chunks of related documents join an answer that goes ahead.
        await apply_related_document_expansion(ctx)
        apply_parent_context_expansion(ctx)
        if await topic_blocks_context(ctx):
            return
        if ret.selected_chunks and not ctx.generation.not_found:
            await self._detect_conflicts(ctx)

    @staticmethod
    async def _rerank(ctx: ChatContext) -> bool:
        """Rerank within the rerank budget; return True when it degraded (R05-04).

        A degraded rerank keeps the retrieval order (``_rerank_chunks`` with reranking off)
        and the run continues without rerank scores.
        """
        ret = ctx.retrieval

        def rerank(enabled: bool) -> Awaitable[tuple[list[RetrievedChunk], RerankResult]]:
            return _rerank_chunks(
                query=ctx.question,
                chunks=ret.retrieved_chunks,
                enabled=enabled,
                final_top_k=ret.final_top_k,
                settings_override=ctx.config.rerank_settings,
                resolved_profile=aux_profile(ctx, "rerank"),
                context_boundary=ctx.context_boundary,
                rerank_profile=ctx.config.rerank_profile,
                organization_id=ctx.request.organization_id,
            )

        if ret.rerank_applied:
            outcome = await run_with_budget(ctx, "rerank", lambda: rerank(True))
            if outcome.completed and outcome.value is not None:
                ret.selected_chunks, ret.rerank_result = outcome.value
                return False
            ret.rerank_applied = False
            ret.selected_chunks, ret.rerank_result = await rerank(False)
            return True
        ret.selected_chunks, ret.rerank_result = await rerank(False)
        return False

    @staticmethod
    def _decide_not_found(ctx: ChatContext) -> None:
        ret = ctx.retrieval
        ver = ctx.verification
        confidence = ctx.deps.confidence_service
        ver.confidence_signals = _to_confidence_signals(
            chunks=ret.selected_chunks, rerank_applied=ret.rerank_applied
        )
        pre_freshness_multiplier = _compute_freshness_multiplier(
            ret.freshness_stale_count, len(ret.selected_chunks)
        )
        result = confidence.score(
            chunks=ver.confidence_signals,
            citation_count=0,
            citation_validation_score=1.0,
            not_found_signal=False,
            freshness_multiplier=pre_freshness_multiplier,
        )
        ver.confidence_score = result.score
        ver.confidence_category = result.category
        ver.confidence_explanation = result.explanation
        min_chunks_for_answer = (
            ret.context_pack_result.not_found_min_chunks
            if ret.context_pack_result is not None
            else 1
        )
        ctx.generation.not_found = len(
            ret.selected_chunks
        ) < min_chunks_for_answer or ver.confidence_score < not_found_threshold(ctx)
        if ctx.generation.not_found:
            result = confidence.score(
                chunks=ver.confidence_signals,
                citation_count=0,
                citation_validation_score=1.0,
                not_found_signal=True,
                freshness_multiplier=pre_freshness_multiplier,
            )
            ver.confidence_score = result.score
            ver.confidence_category = result.category
            ver.confidence_explanation = result.explanation

    @staticmethod
    async def _detect_conflicts(ctx: ChatContext) -> None:
        ret = ctx.retrieval
        # R09-09: the profile over the org-resolved flag; never when the plan excludes it.
        enabled = gate_for(ctx).allowed("conflict_detection")
        min_docs = settings.conflict_detection_min_source_docs
        ret.conflict_detection_enabled = enabled
        if not enabled:
            return
        detection_chunks = _build_conflict_detection_chunks(
            chunks=ret.selected_chunks,
            parent_context_map=ret.parent_context_map if ret.parent_context_map else None,
            trust_map=ret.freshness_trust_map,
            org_stale_threshold_days=ret.freshness_stale_threshold_days,
        )
        # R12-07: adaptive depth skips the detector when the sources show no disagreement.
        if not await conflict_detection_should_run(ctx, detection_chunks):
            return
        started = perf_counter()
        # R05-04: an exhausted conflict budget skips detection (defaults: no conflict).
        outcome = await run_with_budget(
            ctx,
            "conflict",
            lambda: ctx.deps.conflict_detection_service.detect(
                chunks=detection_chunks,
                min_source_docs=min_docs,
                resolved_profile=aux_profile(ctx, "conflict"),
                context_boundary=ctx.context_boundary,
            ),
        )
        if not outcome.completed or outcome.value is None:
            return
        result = outcome.value
        record_aux_usage(ctx, "conflict", result.usage)
        if result.failed:
            # Not compared is not "no conflict": shown in the trust metadata, never cached.
            record_stage_degradation(ctx, "conflict", "error")
        ret.conflict_detection_result = result
        ret.conflict_detection_applied = result.applied
        ret.conflict_detection_latency_ms = int((perf_counter() - started) * 1000)
        ctx.latencies_ms["conflict_detection"] = ret.conflict_detection_latency_ms
        if ret.conflict_detection_applied:
            log_query_event(
                event="query.conflict_detection.completed",
                organization_id=ctx.request.principal.organization_id,
                user_id=ctx.request.principal.user_id,
                job_id=ctx.job_id,
                agreement_level=result.agreement_level,
                conflict_detected=result.conflict_detected,
                conflict_count=len(result.conflict_pairs),
                preferred_document_ids=result.preferred_document_ids,
                conflicting_document_ids=result.conflicting_document_ids,
                latency_ms=ret.conflict_detection_latency_ms,
            )
