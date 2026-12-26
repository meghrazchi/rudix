"""The CI token budget (docs/roadmap/TOKEN_EFFICIENCY_PLAN.md).

Runs the offline token accounting and compares it with the recorded figures in
``tests/fixtures/token_accounting``. A plan that sends more tokens than recorded plus
``TOLERANCE``, makes one more model call, or cuts an output other than the default rerank
fails. After a deliberate change, record the new figures with ``make token-accounting-update``
and review the diff.

These are token counts with canned answers: they say nothing about answer quality.
"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from agent_tool_loop_support import tool_loop_mode  # noqa: F401  (fixture)
from chat_golden_providers import RecordingChatProvider
from chat_golden_support import GoldenWorld
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import (
    _seed_principal,
    chat_query_client,  # noqa: F401  (fixture)
)
from token_accounting_runs import (
    QUESTIONS,
    run_agent,
    run_chat,
    run_graph,
    seed_corpus,
)
from token_accounting_support import (
    ALL_STAGES,
    DISCLAIMER,
    FIXTURE_DIR,
    LONG_ANSWER,
    Plan,
    corpus,
    cut_outputs,
    long_answer_responder,
    over_budget,
    render_table,
)

from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)
from app.models.enums import OrganizationRole

TOLERANCE = 0.02
UPDATE_ENV = "TOKEN_ACCOUNTING_UPDATE"


def _alone(*names: str, base: dict[str, Any], prefix: str = "") -> list[Plan]:
    """Each switch turned on alone, over ``base``."""
    return [Plan(f"{prefix}{name}", {**base, name: True}) for name in names]


def _profiles(base: dict[str, Any], prefix: str = "") -> list[Plan]:
    return [
        Plan(f"{prefix}profile {name}", {**base, "token_profile": name})
        for name in ("balanced", "economy")
    ]


HIERARCHICAL = {"hierarchical_chunks": True, "feature_enable_parent_context_expansion": True}
CHAT_PLANS = (
    Plan("defaults"),
    *_alone(
        "prompt_cache_layout_enabled",
        "chat_lean_prompt_enabled",
        "chat_near_duplicate_collapse_enabled",
        "rerank_compact_prompt_enabled",
        "rerank_skip_impossible_output_enabled",
        base={},
    ),
    *_profiles({}),
    Plan(
        "profile balanced + rerank_compact_prompt_enabled",
        {"token_profile": "balanced", "rerank_compact_prompt_enabled": True},
    ),
    Plan("all_stages", ALL_STAGES),
    *_alone(
        "chat_adaptive_rewrite_enabled",
        "chat_adaptive_verifier_enabled",
        "chat_adaptive_conflict_enabled",
        base=ALL_STAGES,
        prefix="all_stages + ",
    ),
    *_profiles(ALL_STAGES, "all_stages + "),
    Plan("hierarchical", HIERARCHICAL),
    *_alone("chat_parent_context_dedupe_enabled", base=HIERARCHICAL, prefix="hierarchical + "),
)
AGENT_PLANS = (
    Plan("defaults"),
    Plan("agent_history_cache_hint off", {"agent_history_cache_hint_enabled": False}),
    Plan("agent_lean_tool_results_enabled", {"agent_lean_tool_results_enabled": True}),
    Plan("agent_history_keep_recent_results=2", {"agent_history_keep_recent_results": 2}),
    *_profiles({}),
)
GRAPH_PLANS = (
    Plan("defaults"),
    *_alone(
        "graph_extraction_skip_unlinkable_chunks",
        "graph_extraction_combined_enabled",
        base={},
    ),
    *_profiles({}),
)


# The default reranker's scores never fit their cap and are cut (TOKEN_EFFICIENCY_PLAN.md);
# only the skip (in the profiles) and the compact prompt avoid it. No other stage may be cut.
RERANK_NOT_CUT = ("rerank_compact_prompt_enabled", "rerank_skip_impossible_output_enabled")


def _rerank_is_cut(plan: str) -> bool:
    return plan not in RERANK_NOT_CUT and "profile" not in plan


def _check(surface: str, plans: dict[str, Any], *, units: int, unit: str) -> None:
    report = {"note": DISCLAIMER, "units": units, "unit": unit, "plans": plans}
    print("\n" + render_table(surface, report, unit=unit))
    assert cut_outputs(plans) == [
        f"{name}: rerank"
        for name in plans
        if "rerank" in plans[name]["stages"] and _rerank_is_cut(name)
    ]
    path = FIXTURE_DIR / f"{surface}.json"
    if os.environ.get(UPDATE_ENV) == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return
    recorded = json.loads(path.read_text(encoding="utf-8"))
    assert list(plans) == list(recorded["plans"])
    assert over_budget(recorded, report, tolerance=TOLERANCE) == []


@pytest.mark.asyncio
async def test_chat_questions_stay_within_the_token_budget(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.member)
    await seed_corpus(db_session, organization.id, user.id, corpus())
    world = GoldenWorld(
        user=user,
        organization=organization,
        role=OrganizationRole.member,
        provider=RecordingChatProvider(),
        payload={},
    )
    plans = {plan.name: await run_chat(db_session, monkeypatch, world, plan) for plan in CHAT_PLANS}
    _check("chat", plans, units=len(QUESTIONS), unit="question")


@pytest.mark.asyncio
async def test_a_long_verified_answer_is_never_cut(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Strict verification of a 40-claim answer: every profile returns it whole."""
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.member)
    await seed_corpus(db_session, organization.id, user.id, corpus())
    policies = AiResponsePolicyRepository()
    policy = await policies.create(
        db_session,
        organization_id=organization.id,
        policy_name="Strict",
        grounded_verification_mode="strict",
        grounded_verification_threshold=0.8,
    )
    await policies.activate(db_session, organization_id=organization.id, policy=policy)
    await db_session.commit()
    world = GoldenWorld(
        user=user,
        organization=organization,
        role=OrganizationRole.member,
        provider=RecordingChatProvider(),
        payload={},
    )
    plans = {
        plan.name: await run_chat(
            db_session,
            monkeypatch,
            world,
            plan,
            respond=long_answer_responder,
            expected_answer=LONG_ANSWER,
        )
        for plan in (Plan("defaults"), *_profiles({}))
    }
    assert all("verifier" in plan["stages"] for plan in plans.values())
    _check("chat_long_answer", plans, units=len(QUESTIONS), unit="question")


@pytest.mark.asyncio
@pytest.mark.usefixtures("tool_loop_mode")
async def test_an_agent_run_stays_within_the_token_budget(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, organization, _ = await _seed_principal(db_session, role=OrganizationRole.viewer)
    await seed_corpus(db_session, organization.id, user.id, corpus())
    plans = {
        plan.name: await run_agent(
            db_session, monkeypatch, plan, organization_id=organization.id, user_id=user.id
        )
        for plan in AGENT_PLANS
    }
    _check("agent", plans, units=1, unit="run")


@pytest.mark.asyncio
async def test_graph_extraction_stays_within_the_token_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plans = {plan.name: await run_graph(monkeypatch, plan) for plan in GRAPH_PLANS}
    _check("graph", plans, units=1, unit="extraction of a 20-chunk document")
