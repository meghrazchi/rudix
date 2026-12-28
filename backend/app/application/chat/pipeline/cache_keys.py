"""Key material of the retrieval and answer caches (1.2.0, R12-08).

Every key is a SHA-256 under the organization scope (``app.core.cache``), so the
organization id and its cache version are part of it: a configuration or membership change
of the organization (AI policy, RAG or model profile, prompt template, roles) orphans every
cached result. Besides, each key carries:

- the permission fingerprint (``permission_fingerprint.py``): the readable and citable
  documents in scope and their change times;
- the index generation: the read collection, embedding model and dimensions, and the index
  versions, so a reindex or a generation swap never reuses old results;
- a settings digest: the request options, the resolved profiles, template version, stage
  gate, policy id, and the deployment settings that change retrieval or the answer.

No question, document, or answer text appears in a key.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from time import perf_counter
from typing import Any, Final

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.answer_topics import topics_revision
from app.application.chat.permission_fingerprint import compute_permission_fingerprint
from app.application.chat.pipeline.context import ChatContext
from app.core.config import settings
from app.core.logging import log_query_event
from app.core.metrics import record_chat_result_cache
from app.core.question_normalization import normalise_question
from app.core.token_profile import token_setting
from app.domains.ai.profile.schemas import ResolvedTaskProfile

# Bumped when the stored value shape or the key material changes.
CACHE_KEY_SCHEMA_VERSION: Final = 1

# Deployment settings that change retrieval or the answer of the same question.
_ANSWER_SETTINGS: Final = (
    "retrieval_final_top_k",
    "retrieval_initial_top_k",
    "rerank_default_input_candidates",
    "rerank_default_adapter",
    "hybrid_retrieval_vector_weight",
    "hybrid_retrieval_rrf_k",
    "hybrid_retrieval_exact_match_boost",
    "chat_query_filters_enabled",
    "chat_code_search_enabled",
    "chat_near_duplicate_collapse_enabled",
    "document_relations_enabled",
    "chat_relation_context_enabled",
    "query_rewriting_max_sub_queries",
    "chat_lean_prompt_enabled",
    "chat_sentence_sources_enabled",
    "prompt_cache_layout_enabled",
    "chat_answer_max_output_tokens",
    "chat_context_token_counter",
    "chat_answer_structured_output_enabled",
    "chat_answer_repair_enabled",
    "chat_adaptive_rewrite_enabled",
    "chat_adaptive_simple_max_words",
    "chat_adaptive_moderate_max_sub_queries",
    "chat_adaptive_verifier_enabled",
    "chat_adaptive_verifier_confidence_threshold",
    "chat_adaptive_verifier_sample_rate",
    "chat_adaptive_conflict_enabled",
    "confidence_high_threshold",
    "confidence_medium_threshold",
    "confidence_not_found_threshold",
    "llm_default_provider",
    "openai_llm_model",
    "feature_enable_language_aware_rag",
    "answer_language_workspace_default",
    "feature_enable_parent_context_expansion",
    "parent_context_max_tokens_per_chunk",
    "feature_enable_table_aware_retrieval",
    "table_retrieval_boost_multiplier",
    "feature_enable_ocr_quality_downranking",
    "chat_parent_context_dedupe_enabled",
)

# Whole setting groups that change the answer: every confidence weight, threshold, and
# multiplier (freshness, OCR, conflict, graph), and every rerank knob.
_ANSWER_SETTING_PREFIXES: Final = ("confidence_", "rerank_")


def _answer_settings() -> dict[str, Any]:
    names = set(_ANSWER_SETTINGS)
    names.update(
        name for name in type(settings).model_fields if name.startswith(_ANSWER_SETTING_PREFIXES)
    )
    # The effective values, so a token profile change is a different key.
    return {name: token_setting(name) for name in sorted(names)}


def record_cache_failure(ctx: ChatContext, cache: str, exc: Exception) -> None:
    """A cache step raised: count it, log the error class only, and treat it as a miss."""
    record_chat_result_cache(cache, "error")
    log_query_event(
        event="query.result_cache.failed",
        organization_id=str(ctx.request.organization_id),
        user_id=str(ctx.request.user_id),
        cache=cache,
        error=exc.__class__.__name__,
    )


def sha256(material: str) -> str:
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))


def _profile(profile: ResolvedTaskProfile | None) -> dict[str, Any] | None:
    return profile.model_dump(mode="json") if profile is not None else None


async def ensure_fingerprint(ctx: ChatContext, db_session: AsyncSession) -> str | None:
    """The run's permission fingerprint, computed once per run."""
    state = ctx.cache
    if not state.fingerprint_resolved:
        # Resolved first: a failed computation is not retried later in the run (no fingerprint,
        # no cache), and the caller treats the error as a miss.
        state.fingerprint_resolved = True
        started = perf_counter()
        try:
            state.fingerprint = await _compute(ctx, db_session)
        finally:
            # The fingerprint read runs on every grounded question, hit or miss.
            ctx.latencies_ms["permission_fingerprint"] = int((perf_counter() - started) * 1000)
    return state.fingerprint


async def _compute(ctx: ChatContext, db_session: AsyncSession) -> str | None:
    req = ctx.request
    return await compute_permission_fingerprint(
        db_session,
        principal=req.principal,
        organization_id=req.organization_id,
        user_id=req.user_id,
        user_roles=req.user_roles,
        document_ids=ctx.scope.document_ids,
        max_documents=settings.chat_answer_cache_max_scope_documents,
    )


async def index_generation(ctx: ChatContext) -> str:
    """The read collection, embedding model and dimensions, and index versions."""
    service = ctx.deps.query_retrieval_service
    refresh = getattr(service, "refresh_index_target", None)
    if refresh is not None:
        await refresh()
    return _canonical(
        [
            getattr(service, "qdrant_collection", None),
            service.embedding_model,
            service.vector_size,
            settings.document_index_version,
            list(settings.active_index_versions),
        ]
    )


def _gate_material(ctx: ChatContext) -> Any:
    gate = ctx.config.stage_gate
    if gate is None:
        return None
    verification_enabled, verification_mode, verification_threshold = gate.verification
    pcr_enabled, pcr_mode, pcr_high_risk = gate.planner_critic
    return {
        "flags": dict(gate.flags),
        "plan_excluded": sorted(gate.plan_excluded),
        "reasons": {stage: reason for stage, reason in gate.reasons.items()},
        "verification": [verification_enabled, verification_mode, verification_threshold],
        "planner_critic": [pcr_enabled, pcr_mode, sorted(pcr_high_risk)],
    }


def settings_digest(ctx: ChatContext) -> str:
    """Digest of everything besides the question that shapes retrieval and the answer."""
    cfg = ctx.config
    payload = ctx.request.payload.model_dump(mode="json", exclude={"question", "chat_session_id"})
    template = cfg.answer_prompt_template
    policy = cfg.ai_effective_policy
    material = {
        "payload": payload,
        "rag_profile": (
            [cfg.rag_profile.id, cfg.rag_profile.version, cfg.rag_profile.config]
            if cfg.rag_profile is not None
            else None
        ),
        "rag_profile_source": cfg.rag_profile_source,
        "rerank": asdict(cfg.rerank_settings) if cfg.rerank_settings is not None else None,
        "chat_profile": _profile(cfg.chat_profile),
        "utility_profile": _profile(cfg.utility_profile),
        "rerank_profile": _profile(cfg.rerank_profile),
        "template": (
            [cfg.answer_prompt_version.id, cfg.answer_prompt_version.version_number]
            if cfg.answer_prompt_version is not None
            else None
        ),
        "template_digest": sha256(template) if template is not None else None,
        "policy": [policy.policy_id, policy.source] if policy is not None else None,
        "gate": _gate_material(ctx),
        "detected_language": cfg.detected_language,
        "settings": _answer_settings(),
    }
    if cfg.answer_topics:
        # R19-05: a cached answer was checked, with its context, against these topics.
        material["answer_topics"] = topics_revision(cfg.answer_topics)
    return sha256(_canonical(material))


def answer_space_key(*, fingerprint: str, generation: str, digest: str) -> str:
    """Everything of the answer key except the question (the semantic cache's key space)."""
    return sha256(f"answer|{CACHE_KEY_SCHEMA_VERSION}|{fingerprint}|{generation}|{digest}")


def answer_exact_key(*, space_key: str, question: str) -> str:
    return sha256(f"{space_key}|{normalise_question(question)}")


def retrieval_key(
    *,
    fingerprint: str,
    generation: str,
    digest: str,
    queries: list[str],
    options: dict[str, Any],
) -> str:
    """The access-filtered retrieval of ``queries``. Each query is reduced to its normalized
    text (with the embedding model in ``generation``, this identifies the query embedding)."""
    material = _canonical(
        {
            "schema": CACHE_KEY_SCHEMA_VERSION,
            "fingerprint": fingerprint,
            "generation": generation,
            "digest": digest,
            "queries": [sha256(normalise_question(query)) for query in queries],
            "options": options,
        }
    )
    return sha256(f"retrieval|{material}")
