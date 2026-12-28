"""Adaptive pipeline depth (1.2.0, R12-07).

Decides, per question, whether the optional model stages that a flag, profile, or policy
enabled actually run:

- Rewriting and decomposition (``CHAT_ADAPTIVE_REWRITE_ENABLED``): simple questions skip
  both; moderate questions get at most ``CHAT_ADAPTIVE_MODERATE_MAX_SUB_QUERIES``
  sub-queries; complex questions keep the configured maximum.
- Grounded verification (``CHAT_ADAPTIVE_VERIFIER_ENABLED``): runs in strict mode, when the
  AI response policy forces it, for high-risk questions (planner), when confidence is below
  ``CHAT_ADAPTIVE_VERIFIER_CONFIDENCE_THRESHOLD``, or on a deterministic sample
  (``CHAT_ADAPTIVE_VERIFIER_SAMPLE_RATE``, by assistant message id); skipped otherwise.
- Conflict detection (``CHAT_ADAPTIVE_CONFLICT_ENABLED``): runs when the AI response policy
  requires strict verification, for comparison questions, or when the selected sources
  disagree on a cheap signal (numbers, dates, negation); skipped otherwise.

These checks run only after the stage gate allowed the stage, so they can only remove model
calls, never add one or override a plan exclusion. A ``ran`` decision means adaptive depth let
the stage run; a stage budget that is already used up can still skip it afterwards, and that
skip is reported in ``stage_degradations``, not here. Every decision is recorded in trust
metadata (``pipeline_depth``); every skip also emits a ``skipped`` activity step, counts in
``rudix_chat_stage_skipped_total``, and is logged with names and reasons only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256

from app.application.chat.pipeline.context import ChatContext
from app.core.config import settings
from app.core.logging import log_query_event
from app.core.metrics import record_chat_stage_skipped
from app.core.token_profile import token_flag
from app.domains.chat.schemas.pipeline_depth import (
    AdaptiveDecision,
    AdaptiveReason,
    AdaptiveStage,
    PipelineDepthRecord,
)
from app.domains.chat.services.conflict_detection_service import ConflictDetectionChunk
from app.domains.chat.services.question_complexity import (
    QuestionComplexityResult,
    classify_question,
    max_sub_queries_for,
)
from app.domains.chat.services.source_disagreement import detect_source_disagreement

# Activity step, label, metric stage, and the detail shown for a skipped stage.
_SKIP_STEPS: dict[AdaptiveStage, tuple[str, str, str, str]] = {
    "query_rewriting": (
        "rewriting_query",
        "Refining your question",
        "rewrite",
        "Simple question: searched with your wording",
    ),
    "query_decomposition": (
        "rewriting_query",
        "Refining your question",
        "rewrite",
        "Simple question: searched with your wording",
    ),
    "grounded_verification": (
        "verifying_claims",
        "Checking claims against sources",
        "verify",
        "High confidence: claim check not needed",
    ),
    "conflict_detection": (
        "checking_conflicts",
        "Comparing sources",
        "conflict",
        "No disagreement found on numbers, dates, or negations",
    ),
}
_SAMPLE_BUCKETS = 10_000


@dataclass(frozen=True)
class RewritePlan:
    """``skip``: no rewrite call. ``max_sub_queries``: the cap to pass (``None``: the
    configured maximum; ``0``: rewriting only, no decomposition)."""

    skip: bool = False
    max_sub_queries: int | None = None


def adaptive_depth_active() -> bool:
    return (
        token_flag("chat_adaptive_rewrite_enabled")
        or token_flag("chat_adaptive_verifier_enabled")
        or token_flag("chat_adaptive_conflict_enabled")
    )


def question_complexity(ctx: ChatContext) -> QuestionComplexityResult:
    depth = ctx.depth
    if depth.complexity is None:
        depth.complexity = classify_question(
            ctx.question,
            simple_max_words=settings.chat_adaptive_simple_max_words,
        )
    return depth.complexity


def pipeline_depth_record(ctx: ChatContext) -> PipelineDepthRecord | None:
    """The trust metadata record; ``None`` when every adaptive setting is off."""
    if not adaptive_depth_active():
        return None
    return ctx.depth.to_record(question_complexity(ctx))


async def _skip(
    ctx: ChatContext,
    stage: AdaptiveStage,
    reason: AdaptiveReason,
    *,
    signals: Sequence[str] = (),
) -> None:
    ctx.depth.add(stage, "skipped", reason, signals=signals)
    step_key, label, metric_stage, detail = _SKIP_STEPS[stage]
    record_chat_stage_skipped(metric_stage, reason)
    log_query_event(
        event="query.adaptive_depth.skipped",
        organization_id=str(ctx.request.organization_id),
        user_id=str(ctx.request.user_id),
        request_id=ctx.request.request_id,
        stage=stage,
        reason=reason,
        question_complexity=question_complexity(ctx).level,
    )
    await ctx.emit_step(step_key, label, "skipped", detail=detail)


async def plan_rewrite(
    ctx: ChatContext,
    profile_max_sub_queries: int | None,
    *,
    rewriting_enabled: bool = True,
    decomposition_enabled: bool = True,
) -> RewritePlan:
    """Rewrite plan for a run the stage gate allows to rewrite.

    ``decomposition_enabled=False`` (the RAG profile turned decomposition off) records no
    ``capped`` decision, since there is nothing to limit. ``rewriting_enabled=False`` with
    decomposition on (the profile allows sub-queries only) records the decision on
    ``query_decomposition`` alone, so the trust panel never reports a rewrite the service
    discards.
    """
    if not token_flag("chat_adaptive_rewrite_enabled"):
        return RewritePlan()
    complexity = question_complexity(ctx)
    decomposition_only = decomposition_enabled and not rewriting_enabled
    if complexity.level == "simple":
        stage: AdaptiveStage = "query_decomposition" if decomposition_only else "query_rewriting"
        await _skip(ctx, stage, "simple_question")
        return RewritePlan(skip=True)
    configured = profile_max_sub_queries or settings.query_rewriting_max_sub_queries
    cap = max_sub_queries_for(
        complexity,
        configured_max=configured,
        moderate_max=settings.chat_adaptive_moderate_max_sub_queries,
    )
    reason: AdaptiveReason = (
        "moderate_question" if complexity.level == "moderate" else "complex_question"
    )
    if decomposition_only:
        decision: AdaptiveDecision = "capped" if cap < configured else "ran"
        ctx.depth.add("query_decomposition", decision, reason, max_sub_queries=cap)
        return RewritePlan(max_sub_queries=cap)
    ctx.depth.add("query_rewriting", "ran", reason, max_sub_queries=cap)
    if decomposition_enabled and cap < configured:
        ctx.depth.add("query_decomposition", "capped", reason, max_sub_queries=cap)
    return RewritePlan(max_sub_queries=cap)


def _sampled(ctx: ChatContext, rate: float) -> bool:
    """Deterministic by assistant message id, so a replayed run samples the same way."""
    if rate <= 0.0:
        return False
    digest = sha256(str(ctx.ids.assistant_message_id).encode()).digest()
    return int.from_bytes(digest[:4], "big") % _SAMPLE_BUCKETS < rate * _SAMPLE_BUCKETS


def _verifier_reason(ctx: ChatContext, mode: str) -> AdaptiveReason:
    cfg = ctx.config
    if mode == "strict":
        return "strict_mode"
    policy = cfg.ai_effective_policy
    if policy is not None and policy.grounded_verification_mode != "off":
        return "policy_required"
    if cfg.planner_result is not None and cfg.planner_result.high_risk:
        return "high_risk_question"
    if ctx.verification.confidence_score < settings.chat_adaptive_verifier_confidence_threshold:
        return "low_confidence"
    if _sampled(ctx, settings.chat_adaptive_verifier_sample_rate):
        return "sampled"
    return "confident_answer"


async def verifier_should_run(ctx: ChatContext, mode: str) -> bool:
    """Whether the gate-enabled grounded verifier runs for this answer."""
    if not token_flag("chat_adaptive_verifier_enabled"):
        return True
    reason = _verifier_reason(ctx, mode)
    if reason == "confident_answer":
        await _skip(ctx, "grounded_verification", reason)
        return False
    ctx.depth.add("grounded_verification", "ran", reason)
    return True


async def conflict_detection_should_run(
    ctx: ChatContext, chunks: Sequence[ConflictDetectionChunk]
) -> bool:
    """Whether the gate-enabled conflict detector runs over the selected chunks."""
    if not token_flag("chat_adaptive_conflict_enabled"):
        return True
    cfg = ctx.config
    policy = cfg.ai_effective_policy
    if policy is not None and policy.grounded_verification_mode == "strict":
        ctx.depth.add("conflict_detection", "ran", "policy_required")
        return True
    planner = cfg.planner_result
    if (planner is not None and planner.strategy == "comparison") or (
        "comparison" in question_complexity(ctx).signals
    ):
        ctx.depth.add("conflict_detection", "ran", "comparison_question")
        return True
    signal = detect_source_disagreement(
        ctx.question,
        [(chunk.document_id, chunk.text) for chunk in chunks],
    )
    if signal.document_count < settings.conflict_detection_min_source_docs:
        # The detector skips itself without a model call; nothing to decide.
        return True
    if signal.detected:
        ctx.depth.add("conflict_detection", "ran", "source_disagreement", signals=signal.kinds)
        return True
    await _skip(ctx, "conflict_detection", "no_source_disagreement")
    return False
