"""A plan without a stage never incurs its cost, on both transports (0.9.0, R09-09).

Every optional stage is switched on three ways at once: the environment flags (graph
retrieval and tool orchestration through organisation overrides), an organisation default
RAG profile, and an AI response policy that forces standard grounded verification. The
plan's ``stage_limits`` exclude all eight optional stages. Fake providers count every call:
no rewrite, rerank, conflict, verifier, refiner, or tree-search call happens, graph
expansion and tool orchestration never start, the ledger holds embeddings and generation
only, and the trust metadata lists every stage as ``plan_excluded``. With the limits removed
the same questions make those calls again.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from chat_aux_support import AUX_QUESTION, AUX_RESPONDERS, enable_all_aux_stages
from chat_golden_providers import RecordingChatProvider, install_providers
from chat_golden_support import GoldenWorld, SeedDoc, ask_http, ask_ws, seed_documents
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_golden_transcripts import HIGH_RISK_QUESTION, TEXT_A, TEXT_B
from test_chat_query_api import (
    _seed_principal,
    chat_query_client,  # noqa: F401  (pytest fixture re-export)
)

from app.application.chat.pipeline.deps import default_deps
from app.core.config import settings
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalResult
from app.domains.quota.schemas.stage_limits import OPTIONAL_STAGES
from app.domains.quota.services.quota_service import upsert_policy_with_log
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import ChatRole, OrganizationRole
from app.models.rag_profile import RagProfile
from app.models.usage import UsageEvent

pytestmark = pytest.mark.asyncio

OPTIONAL_KINDS = frozenset({"rewrite", "rerank", "conflict", "verifier", "refiner", "tree_search"})
OPTIONAL_LEDGER_STAGES = frozenset({"rewrite", "rerank", "conflict", "verifier", "refiner"})
PROFILE_CONFIG: dict[str, Any] = {
    "rerank_enabled": True,
    "query_rewriting_enabled": True,
    "query_decomposition_enabled": True,
    "conflict_detection_enabled": True,
    "grounded_answer_verification_enabled": True,
    "grounded_answer_verification_mode": "standard",
    "planner_critic_refiner_enabled": True,
    "planner_critic_refiner_mode": "always",
}


async def _world(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, provider: RecordingChatProvider
) -> GoldenWorld:
    enable_all_aux_stages(monkeypatch)
    user, organization, _ = await _seed_principal(db_session)
    world = GoldenWorld(
        user=user,
        organization=organization,
        role=OrganizationRole.member,
        provider=provider,
        payload={},
    )
    await seed_documents(
        db_session, world, [SeedDoc("a", TEXT_A, 0.92), SeedDoc("b", TEXT_B, 0.88)]
    )
    flags = FeatureFlagService()
    for name in ("graph_rag", "chat_tool_orchestration"):
        await flags.set_flag(
            db_session,
            organization_id=organization.id,
            flag_name=name,
            enabled=True,
            reason="test",
            overridden_by_user_id=None,
        )
    db_session.add(
        RagProfile(
            organization_id=organization.id,
            name="All stages",
            is_default=True,
            config=PROFILE_CONFIG,
        )
    )
    repo = AiResponsePolicyRepository()
    policy = await repo.create(
        db_session,
        organization_id=organization.id,
        policy_name="Verify everything",
        grounded_verification_mode="standard",
    )
    await repo.activate(db_session, organization_id=organization.id, policy=policy)
    await db_session.commit()
    return world


async def _set_stage_limits(
    db_session: AsyncSession, world: GoldenWorld, limits: dict[str, bool] | None
) -> None:
    await upsert_policy_with_log(
        db_session,
        organization_id=world.organization.id,
        limits={},
        updated_by_id=None,
        change_note="test",
        stage_limits=limits,
    )
    await db_session.commit()


async def _ask_both(
    transport: str,
    *,
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    world: GoldenWorld,
) -> None:
    for question in (AUX_QUESTION, HIGH_RISK_QUESTION):
        world.payload = {"question": question, "top_k": 3, "rerank": True}
        if transport == "http":
            outcome = await ask_http(client, world)
        else:
            outcome = await ask_ws(db_session, monkeypatch, world)
        assert "response" in outcome, outcome


async def _usage_rows(
    db_session: AsyncSession, world: GoldenWorld, *, skip: set[Any] | None = None
) -> list[UsageEvent]:
    rows = await db_session.execute(
        select(UsageEvent)
        .where(UsageEvent.organization_id == world.organization.id)
        .where(UsageEvent.event_type == "chat.completion")
    )
    return [row for row in rows.scalars().all() if row.id not in (skip or set())]


async def _trust(
    db_session: AsyncSession, world: GoldenWorld, *, skip: set[Any] | None = None
) -> dict[Any, dict[str, Any]]:
    rows = await db_session.execute(
        select(ChatMessage.id, ChatMessage.trust_metadata_json)
        .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
        .where(ChatSession.organization_id == world.organization.id)
        .where(ChatMessage.role == ChatRole.assistant.value)
    )
    return {
        message_id: trust
        for message_id, trust in rows.all()
        if trust is not None and message_id not in (skip or set())
    }


def _graph_queries(expand: AsyncMock) -> int:
    return sum(1 for call in expand.await_args_list if call.kwargs.get("graph_enabled") is True)


@pytest.mark.parametrize("transport", ["http", "ws"])
async def test_plan_excluded_stages_make_no_provider_call(
    transport: str,
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = RecordingChatProvider(responders=AUX_RESPONDERS)
    install_providers(monkeypatch, provider)
    expand = AsyncMock(return_value=GraphRetrievalResult(graph_context_enabled=True))
    monkeypatch.setattr(default_deps.graph_retrieval_service, "expand", expand)
    orchestrate = default_deps.chat_tool_orchestrator.orchestrate
    orchestrations: list[Any] = []

    def _orchestrate(**kwargs: Any) -> Any:
        orchestrations.append(kwargs)
        return orchestrate(**kwargs)

    monkeypatch.setattr(default_deps.chat_tool_orchestrator, "orchestrate", _orchestrate)
    world = await _world(db_session, monkeypatch, provider)
    await _set_stage_limits(db_session, world, dict.fromkeys(OPTIONAL_STAGES, False))

    await _ask_both(
        transport,
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
        world=world,
    )

    kinds = [kind for kind, _ in provider.calls]
    assert kinds == ["answer", "answer"], kinds
    # The retrieval optimizer always calls ``expand``; the graph is queried only when enabled.
    assert _graph_queries(expand) == 0
    assert orchestrations == []
    rows = await _usage_rows(db_session, world)
    assert len(rows) == 2
    for row in rows:
        meta = row.metadata_json
        assert {entry["stage"] for entry in meta["token_ledger"]} == {"retrieve", "generate"}
        assert set(meta["stage_costs"]) == {"retrieve", "generate"}
        assert meta["plan_key"] == "manual"
        assert meta["rerank_enabled"] is False
    trust = await _trust(db_session, world)
    assert len(trust) == 2
    for record in trust.values():
        assert {(s["stage"], s["reason"]) for s in record["stage_skips"]} == {
            (stage, "plan_excluded") for stage in OPTIONAL_STAGES
        }
        assert record["grounded_verification"]["applied"] is False

    # Without the limits the same questions make the optional calls again.
    provider.calls.clear()
    seen_rows = {row.id for row in rows}
    seen_messages = set(trust)
    await _set_stage_limits(db_session, world, None)
    await _ask_both(
        transport,
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
        world=world,
    )

    kinds = [kind for kind, _ in provider.calls]
    assert OPTIONAL_KINDS <= set(kinds), kinds
    assert _graph_queries(expand) > 0
    assert orchestrations
    rows = await _usage_rows(db_session, world, skip=seen_rows)
    assert len(rows) == 2
    stages: set[str] = set()
    for row in rows:
        stages.update(entry["stage"] for entry in row.metadata_json["token_ledger"])
        stages.update(row.metadata_json["stage_costs"])
    assert OPTIONAL_LEDGER_STAGES <= stages
    trust = await _trust(db_session, world, skip=seen_messages)
    assert len(trust) == 2
    assert all(record["stage_skips"] == [] for record in trust.values())


async def test_a_partial_plan_skips_only_the_excluded_stages(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = RecordingChatProvider(responders=AUX_RESPONDERS)
    install_providers(monkeypatch, provider)
    monkeypatch.setattr(
        default_deps.graph_retrieval_service,
        "expand",
        AsyncMock(return_value=GraphRetrievalResult(graph_context_enabled=True)),
    )
    world = await _world(db_session, monkeypatch, provider)
    await _set_stage_limits(db_session, world, {"rerank": False, "grounded_verification": False})

    await _ask_both(
        "http",
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
        world=world,
    )

    kinds = set(kind for kind, _ in provider.calls)
    assert "rerank" not in kinds and "verifier" not in kinds
    assert {"rewrite", "conflict", "tree_search"} <= kinds
    trust = await _trust(db_session, world)
    assert len(trust) == 2
    for record in trust.values():
        assert {s["stage"] for s in record["stage_skips"]} == {"rerank", "grounded_verification"}
    assert settings.feature_enable_grounded_answer_verification is True
