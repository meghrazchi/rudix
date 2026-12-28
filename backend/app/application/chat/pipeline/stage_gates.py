"""Stage gate of a chat run: plan stage limits over flags, profiles, and policy (R09-09).

Resolved once per request in ``resolve_config`` from cached per-organisation rows only (the
feature-flag override map and the quota policy's ``stage_limits``), the environment
defaults, the RAG profile, and the AI response policy. No per-request query is added on a
warm cache.

Precedence for each optional stage that calls a model (``OptionalStage``):

1. A plan exclusion (``stage_limits[stage] is False``) always wins, including over an AI
   response policy that forces grounded verification on. Reason ``plan_excluded``.
2. Otherwise exactly the precedence before 0.9.0, with the system flag now resolved for the
   organisation (override, else environment): the RAG profile replaces the flag for
   conflict detection, grounded verification, and planner-critic-refiner; the policy forces
   verification on; rewriting needs the flag and profile rewriting or decomposition; rerank
   follows the profile (on without one). Reasons ``flag_off`` and ``profile_off``.

With no stage limits and no overrides every value equals the pre-0.9.0 resolution
(``tests/test_stage_gates.py``). The token ledger refuses entries for excluded stages
(``ledger.StageNotAllowedError``) as defence in depth; the gate check precedes every call.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.controls import (
    _resolve_grounded_verification_controls,
    _resolve_planner_critic_controls,
)
from app.core.logging import log_query_event
from app.core.metrics_billing import record_chat_stage_blocked
from app.domains.admin.services.feature_flag_service import FeatureFlagService, _env_default
from app.domains.quota.schemas.stage_limits import OPTIONAL_STAGES, OptionalStage, excluded_stages
from app.domains.quota.services.quota_service import get_stage_limits_cached
from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig

if TYPE_CHECKING:
    from app.application.chat.pipeline.context import ChatContext

SkipReason = Literal["plan_excluded", "flag_off", "profile_off"]

# Organisation-resolved flags the pipeline reads (FeatureFlagService names).
PIPELINE_FLAGS: tuple[str, ...] = (
    "query_rewriting",
    "hybrid_retrieval",
    "context_packing",
    "dynamic_retrieval_routing",
    "grounded_answer_verification",
    "conflict_detection",
    "planner_critic_refiner",
    "chat_tool_orchestration",
    "tree_search_reasoning",
    "graph_rag",
    # 1.9.0 (R19-02): not a stage; read by persist from the overrides loaded here anyway.
    "ai_security_monitoring",
    # 1.9.0 (R19-05): the restricted topic checks (stages/_topics.py).
    "ai_security_inline_guard",
    # 1.9.0 (R19-06): vector search leaves out restricted documents.
    "data_scan_policies_v2",
)

# Token-ledger stage label -> optional stage. Tree search records its candidates as
# ``generate`` and graph retrieval and tool orchestration record no ledger entry, so those
# three are enforced by the gate alone.
LEDGER_STAGE_TO_OPTIONAL: dict[str, OptionalStage] = {
    "rewrite": "query_rewriting",
    "rerank": "rerank",
    "conflict": "conflict_detection",
    "verifier": "grounded_verification",
    "refiner": "planner_critic_refiner",
}


@dataclass(frozen=True)
class StageGate:
    flags: Mapping[str, bool]
    plan_excluded: frozenset[OptionalStage]
    reasons: Mapping[OptionalStage, SkipReason | None]
    # (enabled, mode, threshold) and (enabled, mode, high-risk strategies), plan applied.
    verification: tuple[bool, str, float]
    planner_critic: tuple[bool, str, frozenset[str]]
    # Stages the plan excluded although flags, profile, or policy enabled them.
    blocked: frozenset[OptionalStage] = field(default_factory=frozenset)

    def allowed(self, stage: OptionalStage) -> bool:
        return self.reasons.get(stage) is None

    def skip_reason(self, stage: OptionalStage) -> SkipReason | None:
        return self.reasons.get(stage)

    def plan_allows(self, stage: OptionalStage) -> bool:
        return stage not in self.plan_excluded

    def flag(self, name: str) -> bool:
        """The organisation-resolved flag; a plan exclusion of its stage is not applied."""
        if name in self.flags:
            return self.flags[name]
        return _env_default(name)

    def system_enabled(self, stage: OptionalStage, flag_name: str) -> bool:
        """Plan allows the stage and its organisation-resolved flag is on (the caller
        applies the RAG profile itself)."""
        return self.plan_allows(stage) and self.flag(flag_name)

    def skips(self) -> list[tuple[OptionalStage, SkipReason]]:
        return [
            (stage, reason)
            for stage in OPTIONAL_STAGES
            if (reason := self.reasons.get(stage)) is not None
        ]

    def forbidden_ledger_stages(self) -> frozenset[str]:
        return frozenset(
            label
            for label, stage in LEDGER_STAGE_TO_OPTIONAL.items()
            if stage in self.plan_excluded
        )


def _profile_config(config: Mapping[str, Any] | None) -> RagProfileConfig | None:
    return RagProfileConfig.model_validate(dict(config)) if config is not None else None


def resolve_stage_gate(
    *,
    overrides: Mapping[str, bool],
    stage_limits: Mapping[str, object] | None,
    rag_config: Mapping[str, Any] | None,
    effective_policy: Any,
    rerank_enabled: bool,
) -> StageGate:
    """Pure resolution; ``rerank_enabled`` is the profile's rerank setting (on without a
    profile), as ``controls._build_rerank_settings`` resolves it."""
    flags = {name: overrides.get(name, _env_default(name)) for name in PIPELINE_FLAGS}
    profile = _profile_config(rag_config)
    on_reason: SkipReason = "profile_off" if profile is not None else "flag_off"
    verification = _resolve_grounded_verification_controls(
        effective_policy=effective_policy,
        rag_profile=profile,
        system_enabled=flags["grounded_answer_verification"],
    )
    planner_critic = _resolve_planner_critic_controls(
        profile, system_enabled=flags["planner_critic_refiner"]
    )
    conflict = (
        profile.conflict_detection_enabled if profile is not None else flags["conflict_detection"]
    )

    reasons: dict[OptionalStage, SkipReason | None] = {
        "query_rewriting": _rewrite_reason(flags["query_rewriting"], profile),
        "rerank": None if rerank_enabled else "profile_off",
        "conflict_detection": None if conflict else on_reason,
        "grounded_verification": None if verification[0] else on_reason,
        "planner_critic_refiner": None if planner_critic[0] else on_reason,
        "tree_search": None if flags["tree_search_reasoning"] else "flag_off",
        "graph_rag": None if flags["graph_rag"] else "flag_off",
        "chat_tool_orchestration": None if flags["chat_tool_orchestration"] else "flag_off",
    }
    plan_excluded = excluded_stages(stage_limits)
    blocked = frozenset(stage for stage in plan_excluded if reasons[stage] is None)
    for stage in plan_excluded:
        reasons[stage] = "plan_excluded"
    if "grounded_verification" in plan_excluded:
        verification = (False, verification[1], verification[2])
    if "planner_critic_refiner" in plan_excluded:
        planner_critic = (False, planner_critic[1], planner_critic[2])
    return StageGate(
        flags=flags,
        plan_excluded=plan_excluded,
        reasons=reasons,
        verification=verification,
        planner_critic=planner_critic,
        blocked=blocked,
    )


def _rewrite_reason(flag_on: bool, profile: RagProfileConfig | None) -> SkipReason | None:
    if not flag_on:
        return "flag_off"
    if profile is not None and not (
        profile.query_rewriting_enabled or profile.query_decomposition_enabled
    ):
        return "profile_off"
    return None


async def _override_map(
    db_session: AsyncSession, service: FeatureFlagService, organization_id: UUID
) -> dict[str, bool]:
    try:
        return await service.cached_override_map(db_session, organization_id=organization_id)
    except Exception as exc:
        # As the per-flag lookups before 0.9.0: an unreadable override map falls back to
        # the environment defaults. Stage limits never fall back (see below).
        log_query_event(
            event="query.stage_gate.feature_flag_fallback",
            organization_id=str(organization_id),
            error=exc.__class__.__name__,
        )
        return {}


async def load_stage_gate(
    db_session: AsyncSession,
    *,
    feature_flag_service: FeatureFlagService,
    organization_id: UUID,
    rag_config: Mapping[str, Any] | None,
    effective_policy: Any,
    rerank_enabled: bool,
) -> StageGate:
    """Resolve the gate from the cached override map and stage limits.

    A failure to read the stage limits propagates: the plan guarantee fails closed.
    """
    overrides = await _override_map(db_session, feature_flag_service, organization_id)
    stage_limits = await get_stage_limits_cached(db_session, organization_id=organization_id)
    return resolve_stage_gate(
        overrides=overrides,
        stage_limits=stage_limits,
        rag_config=rag_config,
        effective_policy=effective_policy,
        rerank_enabled=rerank_enabled,
    )


def apply_stage_gate(ctx: ChatContext, gate: StageGate) -> None:
    """Store the gate on the run, arm the ledger guard, and count and log plan blocks."""
    ctx.config.stage_gate = gate
    ctx.ledger.forbidden_stages = gate.forbidden_ledger_stages()
    if not gate.blocked:
        return
    for stage in sorted(gate.blocked):
        record_chat_stage_blocked(stage)
    log_query_event(
        event="query.stage_gate.plan_excluded",
        organization_id=str(ctx.request.organization_id),
        user_id=str(ctx.request.user_id),
        request_id=ctx.request.request_id,
        stages=sorted(gate.blocked),
    )


def gate_for(ctx: ChatContext) -> StageGate:
    """The run's gate; before ``resolve_config`` resolved one (helpers called directly),
    the environment resolution with no stage limits, which is the pre-0.9.0 behaviour."""
    gate = ctx.config.stage_gate
    if gate is not None:
        return gate
    cfg = ctx.config
    rerank = cfg.rerank_settings
    return resolve_stage_gate(
        overrides={},
        stage_limits=None,
        rag_config=dict(cfg.rag_profile.config) if cfg.rag_profile is not None else None,
        effective_policy=cfg.ai_effective_policy,
        rerank_enabled=rerank.enabled if rerank is not None else True,
    )
