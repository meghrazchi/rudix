"""Stage 2: AI response policy, answer mode, RAG and model profiles, planner, routing,
tool orchestration, and answer language (R05-01). Order is exactly that of ``query_chat``.

Runs on the read session (R05-02). Only plain snapshots leave this stage: the RAG profile
config, the prompt version, the effective AI policy, the chat ``ResolvedTaskProfile``, and the
set of disabled tools; no ORM object is used after the read session is released.
"""

from dataclasses import replace
from time import perf_counter
from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.config_cache import (
    answer_prompt_version,
    effective_ai_policy,
    rag_profile_for_context,
)
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.controls import _build_rerank_settings
from app.application.chat.pipeline.stage_gates import apply_stage_gate, gate_for, load_stage_gate
from app.application.chat.pipeline.stages._embedding import start_embedding_prefetch
from app.application.chat.pipeline.stages._topics import load_topics, topic_blocks_question
from app.application.chat.scope_inventory import _is_scope_inventory_question
from app.core.config import settings
from app.core.logging import log_query_event
from app.core.token_profile import active_profile, set_organization_profile
from app.domains.ai.profile.rerank_profile import resolve_rerank_profile_cached
from app.domains.ai.profile.schemas import TaskType
from app.domains.ai.profile.service import (
    resolve_task_profile_cached,
    resolve_utility_profile_cached,
)
from app.domains.billing.services.plan_lookup import current_plan_key
from app.domains.chat.services.answer_planner_service import STRATEGY_LABELS
from app.domains.chat.services.language_service import detect_language, resolve_answer_language
from app.domains.chat.services.retrieval_strategy_router import FeatureAvailability
from app.domains.model_provider.services.token_profile_service import organization_token_profile
from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig


class ResolveConfigStage:
    name = "resolve_config"
    runs_when_terminal = True
    optional = False

    async def run(self, ctx: ChatContext) -> None:
        async with ctx.sessions.read() as db_session:
            # First: every later stage reads its token switches under this profile.
            set_organization_profile(
                await organization_token_profile(db_session, ctx.request.organization_id)
            )
            ctx.config.token_profile = active_profile()
            await self._resolve_policy(ctx, db_session)
            await self._resolve_profiles(ctx, db_session)
            # R09-09: plan stage limits and org-resolved flags, before anything can start
            # a provider call (the prefetch below included).
            await self._resolve_gate(ctx, db_session)
            await load_topics(ctx, db_session)
            # R05-04: the original question's embedding overlaps the rest of stage 2 to 4
            # when no later stage can change the retrieval query (stages/_embedding.py).
            start_embedding_prefetch(ctx)
            await self._plan(ctx, db_session)
        # R19-05: a model call, so after the session block; refuses like the policy above.
        await topic_blocks_question(ctx, ctx.question)
        self._resolve_language(ctx)
        await self._emit_steps(ctx)

    async def _resolve_policy(self, ctx: ChatContext, db_session: AsyncSession) -> None:
        req = ctx.request
        deps = ctx.deps
        cfg = ctx.config
        payload = req.payload
        injection_blocked = cfg.injection_blocked
        # AI response policy pre-generation check — topic blocking (F268).
        # Resolve the collection override when the query is scoped to a single collection
        # (source_scope may be a collection-id string). The merged policy is a plain
        # dataclass, cached per organisation and collection (R05-05); no row is kept.
        policy_collection_id = _collection_id_or_none(payload.source_scope)
        cfg.ai_effective_policy = await effective_ai_policy(
            db_session,
            deps,
            organization_id=req.organization_id,
            collection_id=policy_collection_id,
        )
        if cfg.ai_effective_policy.source != "none":
            cfg.ai_policy_collection_id = policy_collection_id
        ai_pre_result = deps.ai_policy_engine.evaluate_pre_generation(
            payload.question, cfg.ai_effective_policy
        )
        cfg.ai_pre_result = ai_pre_result
        if ai_pre_result.blocked and not injection_blocked:
            log_query_event(
                event="query.rejected.policy_topic_blocked",
                organization_id=req.principal.organization_id,
                user_id=req.principal.user_id,
                job_id=ctx.job_id,
                status_code=status.HTTP_200_OK,
                violated_rules=ai_pre_result.violated_rules,
            )

        cfg.answer_mode_result = deps.answer_mode_service.classify(question=payload.question)
        cfg.scope_inventory_requested = _is_scope_inventory_question(payload.question)
        if cfg.answer_mode_result.mode == "grounded" and not cfg.scope_inventory_requested:
            cfg.answer_prompt_version = await answer_prompt_version(
                db_session, organization_id=req.organization_id
            )
            cfg.answer_prompt_template = cfg.answer_prompt_version.content

    async def _resolve_profiles(self, ctx: ChatContext, db_session: AsyncSession) -> None:
        req = ctx.request
        cfg = ctx.config
        ctx.latencies_ms = {}
        ctx.total_started = perf_counter()
        ctx.retrieval.embedding_model = ctx.deps.query_retrieval_service.embedding_model
        resolved_rag = await rag_profile_for_context(
            db_session, organization_id=req.organization_id, collection_id=None
        )
        cfg.rag_profile = resolved_rag.profile
        cfg.rag_profile_source = resolved_rag.source
        cfg.rerank_settings = _build_rerank_settings(
            dict(cfg.rag_profile.config) if cfg.rag_profile is not None else None
        )
        ctx.generation.not_found = cfg.blocked
        ctx.retrieval.final_top_k = req.payload.top_k or settings.retrieval_final_top_k
        cfg.query_rewrite_preview_enabled = settings.feature_enable_query_rewrite_preview

        # Resolve the effective model profile for this organisation (F223).
        cfg.chat_profile = await resolve_task_profile_cached(
            db_session,
            organization_id=req.organization_id,
            task_type=TaskType.chat,
        )
        # R12-02: auxiliary stages run on the helper model (chat model when none is set).
        cfg.utility_profile = await resolve_utility_profile_cached(
            db_session,
            organization_id=req.organization_id,
            chat_profile=cfg.chat_profile,
        )
        # R12-03: which reranker runs (listwise LLM, hosted API, or self-hosted).
        cfg.rerank_profile = await resolve_rerank_profile_cached(
            db_session, organization_id=req.organization_id
        )

    @staticmethod
    async def _resolve_gate(ctx: ChatContext, db_session: AsyncSession) -> None:
        req = ctx.request
        cfg = ctx.config
        rerank = cfg.rerank_settings
        assert rerank is not None
        gate = await load_stage_gate(
            db_session,
            feature_flag_service=ctx.deps.feature_flag_service,
            organization_id=req.organization_id,
            rag_config=dict(cfg.rag_profile.config) if cfg.rag_profile is not None else None,
            effective_policy=cfg.ai_effective_policy,
            rerank_enabled=rerank.enabled,
        )
        apply_stage_gate(ctx, gate)
        if rerank.enabled and not gate.plan_allows("rerank"):
            cfg.rerank_settings = replace(rerank, enabled=False)
        cfg.plan_key = await _plan_key(db_session, req.organization_id)

    async def _plan(self, ctx: ChatContext, db_session: AsyncSession) -> None:
        req = ctx.request
        deps = ctx.deps
        cfg = ctx.config
        payload = req.payload
        assert cfg.answer_mode_result is not None
        rag_profile = cfg.rag_profile
        gate = gate_for(ctx)
        graph_allowed = gate.allowed("graph_rag")
        grounded_question = (
            not cfg.injection_blocked
            and not ctx.generation.not_found
            and cfg.answer_mode_result.mode == "grounded"
            and not cfg.scope_inventory_requested
        )
        # Planner: classify question strategy and flag high-risk answers (F339).
        # Keyword heuristics only; also runs for dynamic routing (F341).
        # R09-09: resolved by the stage gate (profile over the org-resolved flag, plan last).
        cfg.pcr_enabled, cfg.pcr_mode, cfg.pcr_high_risk = gate.planner_critic
        cfg.routing_enabled = gate.flag("dynamic_retrieval_routing")
        if (cfg.pcr_enabled or cfg.routing_enabled) and grounded_question:
            cfg.planner_result = deps.answer_planner.classify(
                question=payload.question,
                graph_context_available=graph_allowed,
                connector_search_scope=False,
                high_risk_strategies_override=cfg.pcr_high_risk,
            )
        planner_strategy = (
            cfg.planner_result.strategy if cfg.planner_result is not None else "standard"
        )

        # Dynamic retrieval strategy routing (F341).
        if cfg.routing_enabled and grounded_question:
            profile_cfg_for_routing = (
                RagProfileConfig.model_validate(dict(rag_profile.config))
                if rag_profile is not None
                else None
            )
            cfg.route_result = deps.retrieval_strategy_router.route(
                planner_strategy=planner_strategy,
                features=FeatureAvailability(
                    hybrid_retrieval_enabled=gate.flag("hybrid_retrieval"),
                    graph_rag_enabled=graph_allowed,
                    parent_context_expansion_enabled=settings.feature_enable_parent_context_expansion,
                    keyword_retrieval_enabled=gate.flag("hybrid_retrieval"),
                ),
                profile_override=(
                    profile_cfg_for_routing.retrieval_strategy_override
                    if profile_cfg_for_routing is not None
                    else None
                ),
                request_override=payload.retrieval_strategy_override,
                allow_user_override=settings.feature_enable_retrieval_strategy_user_override,
            )

        # Adaptive tool orchestration (F342): authorize pipeline tools for this query.
        if gate.allowed("chat_tool_orchestration") and grounded_question:
            feature_availability: dict[str, bool] = {
                "feature_enable_connectors": settings.feature_enable_connectors,
                "feature_enable_graph_rag": graph_allowed,
            }
            # R13-05: every override field applies (F173), not only ``enabled``.
            overrides = await deps.chat_tool_policy_repo.overrides_cached(
                db_session,
                organization_id=req.organization_id,
            )
            cfg.tool_policy_disabled = frozenset(
                name for name, override in overrides.items() if not override.enabled
            )
            cfg.orchestration_result = deps.chat_tool_orchestrator.orchestrate(
                planner_strategy=planner_strategy,
                principal=req.principal,
                feature_availability=feature_availability,
                disabled_tool_names=cfg.tool_policy_disabled,
                source_scope_mode=payload.scope_mode,
                overrides=overrides,
            )

    @staticmethod
    def _resolve_language(ctx: ChatContext) -> None:
        # Language detection and answer language resolution (F231).
        req = ctx.request
        cfg = ctx.config
        if settings.feature_enable_language_aware_rag and not cfg.injection_blocked:
            cfg.detected_language = detect_language(req.payload.question)
            cfg.answer_language_used = resolve_answer_language(
                mode=req.payload.answer_language,
                detected_language=cfg.detected_language,
                workspace_default=settings.answer_language_workspace_default,
            )
            log_query_event(
                event="query.language.detected",
                organization_id=req.principal.organization_id,
                user_id=req.principal.user_id,
                detected_language=cfg.detected_language,
                answer_language_mode=req.payload.answer_language,
                answer_language_used=cfg.answer_language_used,
            )

    @staticmethod
    async def _emit_steps(ctx: ChatContext) -> None:
        cfg = ctx.config
        await ctx.emit_step("understanding_question", "Understanding your question", "success")
        if cfg.pcr_enabled and cfg.planner_result is not None:
            await ctx.emit_step(
                "planning_answer",
                "Planning answer strategy",
                "success",
                detail=STRATEGY_LABELS.get(
                    cfg.planner_result.strategy, cfg.planner_result.strategy
                ),
            )
        if cfg.routing_enabled and cfg.route_result is not None:
            await ctx.emit_step(
                "selecting_strategy",
                "Selecting search strategy",
                "success",
                detail=cfg.route_result.method_label,
            )
        if (
            gate_for(ctx).allowed("chat_tool_orchestration")
            and cfg.orchestration_result is not None
        ):
            await ctx.emit_step(
                "tool_orchestration",
                "Orchestrating available tools",
                "success",
                detail=(
                    f"{cfg.orchestration_result.authorized_count} of "
                    f"{cfg.orchestration_result.tool_count} tools authorized"
                ),
            )
        await ctx.emit_step("checking_sources", "Checking accessible sources", "running")


async def _plan_key(db_session: AsyncSession, organization_id: UUID) -> str | None:
    """The plan key for usage metadata; ``None`` (label ``other``) when it cannot be read,
    so cost reporting never fails a question."""
    try:
        return await current_plan_key(db_session, organization_id=organization_id)
    except Exception as exc:
        log_query_event(
            event="query.plan_key.unavailable",
            organization_id=str(organization_id),
            error=exc.__class__.__name__,
        )
        return None


def _collection_id_or_none(source_scope: object) -> UUID | None:
    """The collection id when ``source_scope`` is a collection-id string (F268 rule)."""
    if source_scope is None:
        return None
    try:
        return UUID(str(source_scope))
    except (ValueError, AttributeError):
        return None
