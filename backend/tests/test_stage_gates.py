"""Stage gate precedence (0.9.0, R09-09, R09-08).

The reference functions below are the resolution the pipeline used before 0.9.0 (read from
the stage modules at ``develop`` before B2): with no stage limits and no organisation
overrides the gate must reproduce them for every combination of flag, profile, and policy.
"""

from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.context import ConfigState
from app.application.chat.pipeline.ledger import StageNotAllowedError, TokenLedger
from app.application.chat.pipeline.stage_gates import (
    LEDGER_STAGE_TO_OPTIONAL,
    PIPELINE_FLAGS,
    StageGate,
    apply_stage_gate,
    gate_for,
    load_stage_gate,
    resolve_stage_gate,
)
from app.core.config import settings
from app.core.metrics_billing import CHAT_STAGE_BLOCKED_TOTAL, plan_label
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.quota.schemas.stage_limits import (
    OPTIONAL_STAGES,
    UnknownStageError,
    excluded_stages,
    validate_stage_limits,
)
from app.domains.quota.services.quota_service import upsert_policy_with_log
from app.models.organization import Organization

# Gate flag name -> settings attribute.
_FLAG_ATTRS = {name: f"feature_enable_{name}" for name in PIPELINE_FLAGS}
# Every flag of the matrix: the seven optional-stage flags and the three plumbing flags.
_PROFILES: dict[str, dict[str, Any] | None] = {
    "none": None,
    "on": {
        "rerank_enabled": True,
        "query_rewriting_enabled": True,
        "query_decomposition_enabled": False,
        "conflict_detection_enabled": True,
        "grounded_answer_verification_enabled": True,
        "grounded_answer_verification_mode": "standard",
        "planner_critic_refiner_enabled": True,
        "planner_critic_refiner_mode": "always",
    },
    "off": {
        "rerank_enabled": False,
        "query_rewriting_enabled": False,
        "query_decomposition_enabled": False,
        "conflict_detection_enabled": False,
        "grounded_answer_verification_enabled": False,
        "planner_critic_refiner_enabled": False,
    },
    "decompose_only": {"query_rewriting_enabled": False, "query_decomposition_enabled": True},
}
_POLICIES = {
    "none": SimpleNamespace(grounded_verification_mode="off", grounded_verification_threshold=None),
    "strict": SimpleNamespace(
        grounded_verification_mode="strict", grounded_verification_threshold=0.9
    ),
}


def _profile_obj(config: dict[str, Any] | None) -> Any:
    from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig

    return RagProfileConfig.model_validate(config) if config is not None else None


def _legacy(config: dict[str, Any] | None, policy: Any) -> dict[str, Any]:
    """The pre-0.9.0 resolution, read straight from ``settings``."""
    profile = _profile_obj(config)
    rewrite = settings.feature_enable_query_rewriting and (
        profile is None or profile.query_rewriting_enabled or profile.query_decomposition_enabled
    )
    conflict = (
        profile.conflict_detection_enabled
        if profile is not None
        else settings.feature_enable_conflict_detection
    )
    gv_enabled = settings.feature_enable_grounded_answer_verification
    gv_mode, gv_threshold = "standard", 0.7
    if profile is not None:
        gv_enabled = profile.grounded_answer_verification_enabled
        gv_mode = profile.grounded_answer_verification_mode
        gv_threshold = profile.grounded_answer_verification_threshold
    if policy.grounded_verification_mode != "off":
        gv_enabled, gv_mode = True, policy.grounded_verification_mode
        if policy.grounded_verification_threshold is not None:
            gv_threshold = policy.grounded_verification_threshold
    pcr_enabled = settings.feature_enable_planner_critic_refiner
    pcr_mode = settings.planner_critic_refiner_mode
    if profile is not None:
        pcr_enabled = profile.planner_critic_refiner_enabled
        pcr_mode = profile.planner_critic_refiner_mode
    return {
        "rewrite_flag": settings.feature_enable_query_rewriting,
        "rewrite_possible": rewrite,
        "rerank": profile.rerank_enabled if profile is not None else True,
        "conflict": conflict,
        "verification": (gv_enabled, gv_mode, gv_threshold),
        "pcr": (pcr_enabled, pcr_mode),
        "tree_search": settings.feature_enable_tree_search_reasoning,
        "graph_rag": settings.feature_enable_graph_rag,
        "tools": settings.feature_enable_chat_tool_orchestration,
        "hybrid": settings.feature_enable_hybrid_retrieval,
        "packing": settings.feature_enable_context_packing,
        "routing": settings.feature_enable_dynamic_retrieval_routing,
    }


def _gate(
    config: dict[str, Any] | None,
    policy: Any,
    *,
    overrides: dict[str, bool] | None = None,
    stage_limits: dict[str, object] | None = None,
) -> StageGate:
    profile = _profile_obj(config)
    return resolve_stage_gate(
        overrides=overrides or {},
        stage_limits=stage_limits,
        rag_config=config,
        effective_policy=policy,
        rerank_enabled=profile.rerank_enabled if profile is not None else True,
    )


def _observed(gate: StageGate) -> dict[str, Any]:
    return {
        "rewrite_flag": gate.system_enabled("query_rewriting", "query_rewriting"),
        "rewrite_possible": gate.allowed("query_rewriting"),
        "rerank": gate.allowed("rerank"),
        "conflict": gate.allowed("conflict_detection"),
        "verification": gate.verification,
        "pcr": gate.planner_critic[:2],
        "tree_search": gate.allowed("tree_search"),
        "graph_rag": gate.allowed("graph_rag"),
        "tools": gate.allowed("chat_tool_orchestration"),
        "hybrid": gate.flag("hybrid_retrieval"),
        "packing": gate.flag("context_packing"),
        "routing": gate.flag("dynamic_retrieval_routing"),
    }


@pytest.mark.parametrize("profile_name", list(_PROFILES))
@pytest.mark.parametrize("policy_name", list(_POLICIES))
def test_null_limits_and_no_overrides_equal_the_pre_change_resolution(
    monkeypatch: pytest.MonkeyPatch, profile_name: str, policy_name: str
) -> None:
    config, policy = _PROFILES[profile_name], _POLICIES[policy_name]
    for values in itertools.product((False, True), repeat=len(PIPELINE_FLAGS)):
        for name, value in zip(PIPELINE_FLAGS, values, strict=True):
            monkeypatch.setattr(settings, _FLAG_ATTRS[name], value)
        gate = _gate(config, policy)
        assert _observed(gate) == _legacy(config, policy), dict(
            zip(PIPELINE_FLAGS, values, strict=True)
        )
        assert gate.plan_excluded == frozenset() and gate.blocked == frozenset()
        assert gate.forbidden_ledger_stages() == frozenset()
        assert all(reason != "plan_excluded" for _, reason in gate.skips())


def test_skip_reasons_name_flag_or_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in PIPELINE_FLAGS:
        monkeypatch.setattr(settings, _FLAG_ATTRS[name], False)
    gate = _gate(None, _POLICIES["none"])
    assert dict(gate.skips()) == {
        "query_rewriting": "flag_off",
        "conflict_detection": "flag_off",
        "grounded_verification": "flag_off",
        "planner_critic_refiner": "flag_off",
        "tree_search": "flag_off",
        "graph_rag": "flag_off",
        "chat_tool_orchestration": "flag_off",
    }
    monkeypatch.setattr(settings, "feature_enable_query_rewriting", True)
    profiled = _gate(_PROFILES["off"], _POLICIES["none"])
    assert profiled.skip_reason("query_rewriting") == "profile_off"
    assert profiled.skip_reason("rerank") == "profile_off"
    assert profiled.skip_reason("conflict_detection") == "profile_off"
    assert profiled.skip_reason("grounded_verification") == "profile_off"
    assert profiled.skip_reason("planner_critic_refiner") == "profile_off"
    assert profiled.skip_reason("graph_rag") == "flag_off"
    assert profiled.allowed("graph_rag") is False


def test_org_overrides_replace_the_environment_default(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in PIPELINE_FLAGS:
        monkeypatch.setattr(settings, _FLAG_ATTRS[name], False)
    gate = _gate(None, _POLICIES["none"], overrides=dict.fromkeys(PIPELINE_FLAGS, True))
    assert gate.flags == dict.fromkeys(PIPELINE_FLAGS, True)
    assert [stage for stage in OPTIONAL_STAGES if not gate.allowed(stage)] == []
    assert gate.verification[0] is True and gate.planner_critic[0] is True

    for name in PIPELINE_FLAGS:
        monkeypatch.setattr(settings, _FLAG_ATTRS[name], True)
    off = _gate(None, _POLICIES["none"], overrides=dict.fromkeys(PIPELINE_FLAGS, False))
    assert {stage for stage, _ in off.skips()} == set(OPTIONAL_STAGES) - {"rerank"}
    assert off.flag("hybrid_retrieval") is False and off.flag("context_packing") is False
    # A flag the gate does not track falls back to the environment.
    assert off.flag("language_aware_rag") is settings.feature_enable_language_aware_rag


def test_profile_still_replaces_the_org_resolved_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = _gate(
        _PROFILES["off"],
        _POLICIES["none"],
        overrides={"conflict_detection": True, "grounded_answer_verification": True},
    )
    assert gate.allowed("conflict_detection") is False
    assert gate.allowed("grounded_verification") is False


@pytest.mark.parametrize("profile_name", ["none", "on"])
def test_plan_exclusion_wins_over_flags_profile_and_policy(
    monkeypatch: pytest.MonkeyPatch, profile_name: str
) -> None:
    for name in PIPELINE_FLAGS:
        monkeypatch.setattr(settings, _FLAG_ATTRS[name], True)
    limits = dict.fromkeys(OPTIONAL_STAGES, False)
    gate = _gate(_PROFILES[profile_name], _POLICIES["strict"], stage_limits=limits)
    for stage in OPTIONAL_STAGES:
        assert gate.allowed(stage) is False
        assert gate.skip_reason(stage) == "plan_excluded"
        assert gate.plan_allows(stage) is False
    assert gate.system_enabled("query_rewriting", "query_rewriting") is False
    assert gate.blocked == frozenset(OPTIONAL_STAGES)
    assert gate.forbidden_ledger_stages() == frozenset(LEDGER_STAGE_TO_OPTIONAL)
    # The flags themselves stay org-resolved; only the stages are excluded.
    assert gate.flag("hybrid_retrieval") is True


def test_policy_forced_verification_with_plan_exclusion_is_off() -> None:
    gate = _gate(None, _POLICIES["strict"], stage_limits={"grounded_verification": False})
    enabled, mode, threshold = gate.verification
    assert enabled is False and mode == "strict" and threshold == 0.9
    assert gate.skip_reason("grounded_verification") == "plan_excluded"
    assert "grounded_verification" in gate.blocked
    assert gate.forbidden_ledger_stages() == frozenset({"verifier"})


def test_plan_exclusion_of_a_disabled_stage_is_not_counted_as_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_conflict_detection", False)
    gate = _gate(None, _POLICIES["none"], stage_limits={"conflict_detection": False})
    assert gate.skip_reason("conflict_detection") == "plan_excluded"
    assert gate.blocked == frozenset()


def test_true_and_missing_limits_allow() -> None:
    gate = _gate(_PROFILES["on"], _POLICIES["none"], stage_limits={"rerank": True})
    assert gate.allowed("rerank") is True
    assert gate.plan_excluded == frozenset()


def test_ledger_refuses_forbidden_stages() -> None:
    ledger = TokenLedger(forbidden_stages=frozenset({"verifier"}))
    ledger.record("generate", "openai", "m", 3, 2)
    with pytest.raises(StageNotAllowedError) as excinfo:
        ledger.record("verifier", "openai", "m", 3, 2)
    assert excinfo.value.stage == "verifier"
    assert [entry.stage for entry in ledger.entries] == ["generate"]


def test_gate_for_falls_back_to_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_conflict_detection", True)
    ctx = SimpleNamespace(config=ConfigState())
    gate = gate_for(ctx)  # type: ignore[arg-type]
    assert gate.allowed("conflict_detection") is True
    assert gate.allowed("rerank") is True
    assert gate.plan_excluded == frozenset()
    stored = _gate(None, _POLICIES["none"], stage_limits={"rerank": False})
    ctx.config.stage_gate = stored
    assert gate_for(ctx) is stored  # type: ignore[arg-type]


def test_apply_stage_gate_arms_the_ledger_and_counts_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.core.metrics_billing.is_metrics_enabled", lambda: True)
    gate = _gate(_PROFILES["on"], _POLICIES["none"], stage_limits={"rerank": False})
    ctx = SimpleNamespace(
        config=ConfigState(),
        ledger=TokenLedger(),
        request=SimpleNamespace(organization_id=uuid4(), user_id=uuid4(), request_id="r"),
    )
    before = CHAT_STAGE_BLOCKED_TOTAL.labels(stage="rerank")._value.get()
    apply_stage_gate(ctx, gate)  # type: ignore[arg-type]
    assert ctx.config.stage_gate is gate
    assert ctx.ledger.forbidden_stages == frozenset({"rerank"})
    assert CHAT_STAGE_BLOCKED_TOTAL.labels(stage="rerank")._value.get() == before + 1
    # Nothing blocked: nothing counted.
    apply_stage_gate(ctx, _gate(None, _POLICIES["none"]))  # type: ignore[arg-type]
    assert ctx.ledger.forbidden_stages == frozenset()
    assert CHAT_STAGE_BLOCKED_TOTAL.labels(stage="rerank")._value.get() == before + 1


async def _org(db_session: AsyncSession) -> Organization:
    org = Organization(name="Gate Org", slug=f"gate-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    return org


async def test_load_stage_gate_reads_overrides_and_policy_limits(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_conflict_detection", False)
    org = await _org(db_session)
    service = FeatureFlagService()
    await service.set_flag(
        db_session,
        organization_id=org.id,
        flag_name="conflict_detection",
        enabled=True,
        reason="pilot",
        overridden_by_user_id=None,
    )
    await upsert_policy_with_log(
        db_session,
        organization_id=org.id,
        limits={},
        updated_by_id=None,
        change_note="test",
        stage_limits={"rerank": False},
    )
    await db_session.commit()
    gate = await load_stage_gate(
        db_session,
        feature_flag_service=service,
        organization_id=org.id,
        rag_config=None,
        effective_policy=_POLICIES["none"],
        rerank_enabled=True,
    )
    assert gate.allowed("conflict_detection") is True
    assert gate.skip_reason("rerank") == "plan_excluded"


async def test_load_stage_gate_falls_back_to_env_when_overrides_fail(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_conflict_detection", True)
    org = await _org(db_session)
    service = FeatureFlagService()

    async def broken(*_args: Any, **_kwargs: Any) -> dict[str, bool]:
        raise RuntimeError("cache down")

    monkeypatch.setattr(service, "cached_override_map", broken)
    gate = await load_stage_gate(
        db_session,
        feature_flag_service=service,
        organization_id=org.id,
        rag_config=None,
        effective_policy=_POLICIES["none"],
        rerank_enabled=True,
    )
    assert gate.allowed("conflict_detection") is True
    assert gate.plan_excluded == frozenset()


def test_validate_stage_limits() -> None:
    assert validate_stage_limits(None) is None
    assert validate_stage_limits({}) == {}
    assert validate_stage_limits({"rerank": False, "graph_rag": True}) == {
        "rerank": False,
        "graph_rag": True,
    }
    with pytest.raises(UnknownStageError) as excinfo:
        validate_stage_limits({"rerank": False, "bogus": True, "alpha": False})
    assert excinfo.value.stages == ["alpha", "bogus"]
    with pytest.raises(ValueError, match="true or false"):
        validate_stage_limits({"rerank": "no"})


def test_excluded_stages_ignores_junk() -> None:
    assert excluded_stages(None) == frozenset()
    assert excluded_stages({"rerank": False, "bogus": False, "graph_rag": 0}) == {"rerank"}


@pytest.mark.parametrize(
    ("plan_key", "label"),
    [
        ("manual", "manual"),
        ("business", "business"),
        ("team-plus_2", "team-plus_2"),
        (None, "other"),
        ("Business", "other"),
        ("x" * 33, "other"),
        ("", "other"),
    ],
)
def test_plan_label(plan_key: str | None, label: str) -> None:
    assert plan_label(plan_key) == label
