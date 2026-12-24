"""The CI token budget (docs/roadmap/TOKEN_EFFICIENCY_PLAN.md).

Runs the offline token accounting and compares it with the recorded figures in
``tests/fixtures/token_accounting``. A plan that sends more tokens than recorded plus
``TOLERANCE``, or makes one more model call, fails. After a deliberate change, record the
new figures with ``make token-accounting-update`` and review the diff.

These are token counts with canned answers: they say nothing about answer quality.
"""

from __future__ import annotations

import json
import os
from typing import Any

import pytest
from agent_tool_loop_support import tool_loop_mode  # noqa: F401  (fixture)
from chat_b2_support import install_fake_redis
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
    Plan,
    corpus,
    over_budget,
    render_table,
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
        base={},
    ),
    Plan("rerank_skip_impossible_output off", {"rerank_skip_impossible_output_enabled": False}),
    *_profiles({}),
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
        "graph_extraction_cache_enabled",
        "graph_extraction_combined_enabled",
        base={},
    ),
    *_profiles({}),
)


def _check(surface: str, plans: dict[str, Any], *, units: int, unit: str) -> None:
    report = {"note": DISCLAIMER, "units": units, "unit": unit, "plans": plans}
    print("\n" + render_table(surface, report, unit=unit))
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
    plans = {}
    for plan in GRAPH_PLANS:
        # An empty cache per plan: the second extraction may reuse the first one's batches.
        install_fake_redis(monkeypatch)
        plans[plan.name] = await run_graph(monkeypatch, plan)
    _check("graph", plans, units=2, unit="extraction of a 20-chunk document")
