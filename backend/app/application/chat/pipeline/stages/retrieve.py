"""Stage 6: vector, keyword, and graph retrieval with access filtering (R05-01).

Every branch is scoped to the organisation and the authorised document ids; chunks the
principal may not cite are removed before anything reaches a prompt. Retrieved text stays
untrusted data. Any failure is reported as ``retrieval_failed`` without details.
"""

from time import perf_counter

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.citation_access import filter_chunks_by_cite_access
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.controls import _augment_retrieval_with_graph_context
from app.application.chat.pipeline.errors import ChatPipelineError
from app.application.chat.pipeline.events import ChatEvent, plural
from app.application.chat.pipeline.request_helpers import _get_qdrant_client
from app.application.chat.pipeline.stage_gates import gate_for
from app.application.chat.pipeline.stages._embedding import build_query_embedder
from app.application.chat.pipeline.stages._evidence import (
    apply_freshness,
    apply_ocr_quality,
    apply_table_boost,
)
from app.application.chat.pipeline.stages._replaced_files import search_past_replaced_files
from app.application.chat.pipeline.stages._retrieval_cache import (
    lookup_retrieval,
    store_retrieval,
)
from app.application.chat.pipeline.stages._retrieval_quality import (
    collapse_duplicate_chunks,
    hybrid_weights,
    narrow_by_query_filters,
)
from app.application.chat.pipeline.stages.policies import record_stage_degradation, stage_budget
from app.core.config import settings
from app.core.logging import log_query_event
from app.domains.chat.services.code_search import codes_in
from app.domains.chat.services.parallel_retrieval_optimizer import (
    ParallelRetrievalBudget,
    ParallelRetrievalResult,
)
from app.domains.chat.services.retrieved_chunk import (
    RetrievedChunk,
    _hybrid_to_retrieved_chunk,
    _to_retrieved_chunk,
    _with_original_ranks,
    retrieval_order,
)
from app.domains.documents.services.ai_restriction import (
    excluded_from_search,
    load_search_exclusions,
)


class RetrieveStage:
    name = "retrieve"
    runs_when_terminal = False
    optional = False

    async def run(self, ctx: ChatContext) -> None:
        req = ctx.request
        ret = ctx.retrieval
        rerank_settings = ctx.config.rerank_settings
        assert rerank_settings is not None
        ret.final_top_k = req.payload.top_k or settings.retrieval_final_top_k
        ret.rerank_applied = bool(req.payload.rerank and rerank_settings.enabled)
        rerank_input_limit = (
            rerank_settings.max_input_candidates or settings.rerank_default_input_candidates
        )
        # Without a reranker the candidates still pass the access, freshness, and quality
        # filters, so more than the final count is needed there too.
        ret.retrieval_top_k = max(
            ret.final_top_k,
            rerank_input_limit if ret.rerank_applied else settings.retrieval_initial_top_k,
        )

        # Retrieval queries: the decomposed set, the single rewritten query, or the question.
        rewrite = ctx.config.query_rewrite_result
        if rewrite is not None and rewrite.decomposition_applied:
            ret.retrieval_queries = [rewrite.primary_query, *list(rewrite.sub_queries)]
        elif rewrite is not None and rewrite.rewriting_applied:
            ret.retrieval_queries = [rewrite.primary_query]
        else:
            ret.retrieval_queries = [ctx.question]

        document_ids = ctx.scope.document_ids
        source_count = len(document_ids) if document_ids is not None else 0
        await ctx.emit_step(
            "checking_sources",
            "Checking accessible sources",
            "success",
            detail=f"Searching {plural(source_count, 'source')}",
        )
        await ctx.emit(ChatEvent(type="retrieval.started"))
        await ctx.emit_step("searching_documents", "Searching knowledge base", "running")
        retrieve_started = perf_counter()
        try:
            # R05-02: short sessions, each closed before the next step: the retrieval
            # branches with access filtering, then the trust, table, and OCR lookups.
            # R09-09: the graph flag comes from the stage gate (org-resolved in stage 2,
            # off when the plan excludes graph retrieval), so no lookup happens here.
            ret.graph_enabled = gate_for(ctx).allowed("graph_rag")
            async with ctx.sessions.short() as db_session:
                await self._retrieve(ctx, db_session)
            found = ret.retrieved_chunks
            async with ctx.sessions.short() as db_session:
                await apply_freshness(ctx, db_session)
            # Replaced files took the places of the search: look again without them.
            await search_past_replaced_files(ctx, found)
            async with ctx.sessions.short() as db_session:
                apply_table_boost(ctx)
                await apply_ocr_quality(ctx, db_session)
        except Exception as exc:
            log_query_event(
                event="query.failed.retrieve",
                organization_id=req.principal.organization_id,
                user_id=req.principal.user_id,
                job_id=ctx.job_id,
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                error=exc.__class__.__name__,
                initial_top_k=ret.retrieval_top_k,
            )
            raise ChatPipelineError(
                code="retrieval_failed",
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                message="Retrieval is unavailable",
            ) from exc
        ctx.latencies_ms["retrieve"] = int((perf_counter() - retrieve_started) * 1000)
        self._record_embeddings(ctx)
        count = len(ret.retrieved_chunks)
        await ctx.emit(ChatEvent(type="retrieval.completed", payload={"chunk_count": count}))
        await ctx.emit_step(
            "searching_documents",
            "Searching knowledge base",
            "warning" if count == 0 else "success",
            detail=f"Found {plural(count, 'relevant passage')}",
            duration_ms=ctx.latencies_ms["retrieve"],
        )

    @staticmethod
    def _record_embeddings(ctx: ChatContext) -> None:
        """One ledger entry per embedded retrieval query, sub-queries included (R05-07).

        Query embeddings stay on the index's embedding model (not profile-routed).
        """
        ret = ctx.retrieval
        records = ret.parallel_result.query_records if ret.parallel_result is not None else []
        for record in records:
            ctx.ledger.record(
                "retrieve",
                None,
                record.embedding_model or ret.embedding_model,
                record.embedding_prompt_tokens,
                0,
            )

    @staticmethod
    async def _retrieve(ctx: ChatContext, db_session: AsyncSession) -> None:
        req = ctx.request
        deps = ctx.deps
        ret = ctx.retrieval
        document_ids = ctx.scope.document_ids
        route_result = ctx.config.route_result
        route_wants_vector_only = route_result is not None and route_result.method == "vector"
        effective_hybrid = gate_for(ctx).flag("hybrid_retrieval") and not route_wants_vector_only
        # R12-10: question filters narrow the authorised ids (a subset, never a widening).
        narrowed_ids = await narrow_by_query_filters(ctx, db_session)
        search_ids = narrowed_ids if narrowed_ids is not None else document_ids
        ret.search_document_ids = search_ids
        vector_weight, exact_match_boost = hybrid_weights(ctx)
        # R12-08: the same access, scope, queries, and index reuse a recent retrieval.
        cache_slot = await lookup_retrieval(
            ctx, db_session, hybrid=effective_hybrid, narrowed_ids=narrowed_ids
        )
        if ctx.cache.retrieval_hit:
            return
        budget = ParallelRetrievalBudget(
            max_parallel_calls=settings.retrieval_parallel_max_calls,
            timeout_ms=settings.retrieval_parallel_timeout_ms,
            max_retry_attempts=settings.retrieval_parallel_max_retry_attempts,
            max_total_tokens=settings.retrieval_parallel_max_total_tokens,
            max_total_cost_usd=(
                None
                if settings.retrieval_parallel_max_total_cost_usd is None
                else settings.retrieval_parallel_max_total_cost_usd  # type: ignore[arg-type]
            ),
        )
        graph_budget = stage_budget(ctx, "graph") if ret.graph_enabled else None
        graph_timeout_ms = (
            max(1, int(graph_budget.seconds * 1000)) if graph_budget is not None else None
        )
        exclusions = (
            await load_search_exclusions(db_session, organization_id=req.organization_id)
            if gate_for(ctx).flag("data_scan_policies_v2")
            else ()
        )
        with excluded_from_search(exclusions):
            parallel_result = await deps.parallel_retrieval_optimizer.execute(
                session=db_session,
                organization_id=req.organization_id,
                document_ids=search_ids,
                queries=ret.retrieval_queries,
                query_retrieval_service=deps.query_retrieval_service,
                keyword_retrieval_service=deps.keyword_retrieval_service,
                graph_retrieval_service=deps.graph_retrieval_service,
                graph_enabled=ret.graph_enabled,
                keyword_enabled=effective_hybrid,
                qdrant_client=_get_qdrant_client(),
                top_k=ret.retrieval_top_k,
                exact_match_boost=exact_match_boost,
                budget=budget,
                index_versions=settings.active_index_versions,
                embed_query=build_query_embedder(ctx),
                graph_timeout_ms=graph_timeout_ms,
                # R06-09: keyword search uses the question's text search configuration.
                query_language=ctx.config.detected_language,
                codes=codes_in(ctx.question) if settings.chat_code_search_enabled else (),
            )
        ret.parallel_result = parallel_result
        if graph_budget is not None and _graph_branch_timed_out(parallel_result):
            # R05-04: the graph branch ran out of budget; retrieval is vector (and keyword).
            record_stage_degradation(ctx, "graph", graph_budget.reason)
        ret.embedding_model = parallel_result.embedding_model or ret.embedding_model
        ret.embedding_prompt_tokens = parallel_result.total_embedding_prompt_tokens
        ret.graph_context_result = parallel_result.graph_result

        merged: dict[str, RetrievedChunk] = {}
        primary_query = ret.retrieval_queries[0]
        code_hits = parallel_result.code_candidates
        code_ids = {hit.chunk_id for hit in code_hits}
        for record in parallel_result.query_records:
            keywords = record.keyword_candidates if effective_hybrid else None
            if keywords is not None or code_hits:
                other = keywords.candidates if keywords is not None else []
                exact = keywords.exact_match_tokens if keywords is not None else []
                hybrid_result = deps.hybrid_retrieval_service.merge(
                    vector_candidates=record.vector_candidates,
                    keyword_candidates=[
                        *code_hits,
                        *(c for c in other if c.chunk_id not in code_ids),
                    ],
                    # Not empty with code hits: it switches the exact-match boost on.
                    exact_match_tokens=exact or (["code"] if code_hits else []),
                    vector_weight=vector_weight,
                    rrf_k=settings.hybrid_retrieval_rrf_k,
                    exact_match_boost=exact_match_boost,
                )
                batch_chunks = [_hybrid_to_retrieved_chunk(c) for c in hybrid_result.candidates]
                if keywords is not None and record.query == primary_query:
                    ret.hybrid_retrieval_enabled = True
                    ret.hybrid_vector_hit_count = hybrid_result.vector_hit_count
                    ret.hybrid_keyword_hit_count = hybrid_result.keyword_hit_count
                    ret.hybrid_exact_match_tokens = hybrid_result.exact_match_tokens
            else:
                batch_chunks = [_to_retrieved_chunk(c) for c in record.vector_candidates]
            for chunk in batch_chunks:
                key = str(chunk.chunk_id)
                if key not in merged or retrieval_order(chunk) > retrieval_order(merged[key]):
                    merged[key] = chunk

        retrieved = sorted(merged.values(), key=retrieval_order, reverse=True)
        retrieved = await deps.source_provenance_service.filter_active_chunks(
            db_session,
            organization_id=req.organization_id,
            chunks=retrieved,
        )
        # Citation-level authorization: remove chunks the principal cannot cite.
        retrieved = await filter_chunks_by_cite_access(
            db_session,
            principal=req.principal,
            organization_id=req.organization_id,
            user_id=req.user_id,
            user_roles=req.user_roles,
            chunks=retrieved,
        )
        retrieved, ret.graph_context_result = await _augment_retrieval_with_graph_context(
            db_session,
            organization_id=req.organization_id,
            question=ctx.question,
            vector_chunks=retrieved,
            allowed_document_ids=search_ids,
            graph_enabled=ret.graph_enabled,
            graph_result=ret.graph_context_result,
        )
        if ret.graph_context_result.chunks:
            # C1 (R10-04): graph expansion runs after the filter above and, for the whole
            # organisation scope, reads chunks of any indexed document; it gets the same
            # citation-level authorization before anything reaches the prompt.
            retrieved = await filter_chunks_by_cite_access(
                db_session,
                principal=req.principal,
                organization_id=req.organization_id,
                user_id=req.user_id,
                user_roles=req.user_roles,
                chunks=retrieved,
            )
        retrieved = await collapse_duplicate_chunks(ctx, db_session, retrieved)
        ret.retrieved_chunks = _with_original_ranks(retrieved)
        if cache_slot is not None:
            await store_retrieval(ctx, cache_slot)


def _graph_branch_timed_out(result: ParallelRetrievalResult) -> bool:
    return any(
        record.branch_name == "graph_expansion"
        and not record.succeeded
        and record.error_code == "timeout"
        for record in result.branch_records
    )
