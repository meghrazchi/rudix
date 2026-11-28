"""Organisation overrides of the section 4.5 flags take effect in the chat pipeline (R09-08).

Seven flags joined the override registry in 0.9.0, and ``query_rewriting`` had an override
before that the pipeline ignored. For each one an override that contradicts the environment
default decides, in both directions; a probe on the stage's provider call or service shows
whether the stage ran.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from chat_aux_support import AUX_QUESTION, AUX_RESPONDERS
from chat_golden_providers import RecordingChatProvider, install_providers
from chat_golden_support import GoldenWorld, SeedDoc, ask_http, seed_documents
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_golden_transcripts import TEXT_A, TEXT_B
from test_chat_query_api import (
    _seed_principal,
    chat_query_client,  # noqa: F401  (pytest fixture re-export)
)

from app.application.chat.pipeline.deps import default_deps
from app.core.config import settings
from app.domains.admin.schemas.feature_flags import ALL_FLAG_NAMES
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.models.chat import ChatMessage, ChatSession
from app.models.enums import ChatRole, OrganizationRole

pytestmark = pytest.mark.asyncio

NEW_FLAGS_090 = (
    "hybrid_retrieval",
    "context_packing",
    "dynamic_retrieval_routing",
    "grounded_answer_verification",
    "conflict_detection",
    "planner_critic_refiner",
    "chat_tool_orchestration",
)


class _Probe:
    """Counts calls to one ``default_deps`` service method, optionally filtered."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        service: object,
        method: str,
        accept: Callable[[dict[str, Any]], bool] = lambda _kwargs: True,
    ) -> None:
        self.count = 0
        original = getattr(service, method)

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if accept(kwargs):
                self.count += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(service, method, wrapper)


def _kind_count(provider: RecordingChatProvider, kind: str) -> int:
    return sum(1 for recorded, _ in provider.calls if recorded == kind)


def _probe_for(
    flag: str, monkeypatch: pytest.MonkeyPatch, provider: RecordingChatProvider
) -> Callable[[], int]:
    if flag == "query_rewriting":
        return lambda: _kind_count(provider, "rewrite")
    if flag == "conflict_detection":
        return lambda: _kind_count(provider, "conflict")
    if flag == "grounded_answer_verification":
        return lambda: _kind_count(provider, "verifier")
    services: dict[str, tuple[object, str, Callable[[dict[str, Any]], bool]]] = {
        "planner_critic_refiner": (default_deps.answer_critic, "evaluate", lambda _k: True),
        "dynamic_retrieval_routing": (
            default_deps.retrieval_strategy_router,
            "route",
            lambda _k: True,
        ),
        "chat_tool_orchestration": (
            default_deps.chat_tool_orchestrator,
            "orchestrate",
            lambda _k: True,
        ),
        "context_packing": (default_deps.context_packer_service, "pack", lambda _k: True),
        "hybrid_retrieval": (
            default_deps.parallel_retrieval_optimizer,
            "execute",
            lambda kwargs: kwargs.get("keyword_enabled") is True,
        ),
    }
    service, method, accept = services[flag]
    probe = _Probe(monkeypatch, service, method, accept)
    return lambda: probe.count


async def _ask_with_override(
    *,
    flag: str,
    env_value: bool,
    override: bool | None,
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> int:
    monkeypatch.setattr(settings, f"feature_enable_{flag}", env_value)
    monkeypatch.setattr(settings, "planner_critic_refiner_mode", "always")
    provider = RecordingChatProvider(responders=AUX_RESPONDERS)
    install_providers(monkeypatch, provider)
    probe = _probe_for(flag, monkeypatch, provider)
    user, organization, _ = await _seed_principal(db_session)
    world = GoldenWorld(
        user=user,
        organization=organization,
        role=OrganizationRole.member,
        provider=provider,
        payload={"question": AUX_QUESTION, "top_k": 3, "rerank": False},
    )
    await seed_documents(
        db_session, world, [SeedDoc("a", TEXT_A, 0.92), SeedDoc("b", TEXT_B, 0.88)]
    )
    if override is not None:
        await FeatureFlagService().set_flag(
            db_session,
            organization_id=organization.id,
            flag_name=flag,
            enabled=override,
            reason="R09-08 test",
            overridden_by_user_id=None,
        )
    await db_session.commit()
    outcome = await ask_http(client, world)
    assert "response" in outcome, outcome
    if flag == "query_rewriting":
        # The debug block reports the organisation-resolved flag.
        expected = env_value if override is None else override
        assert outcome["response"]["debug"]["query_rewriting_enabled"] is expected
    if flag == "hybrid_retrieval":
        # The trust panel reports the organisation-resolved flag, not the env default.
        trust = (
            await db_session.execute(
                select(ChatMessage.trust_metadata_json)
                .join(ChatSession, ChatSession.id == ChatMessage.chat_session_id)
                .where(ChatSession.organization_id == organization.id)
                .where(ChatMessage.role == ChatRole.assistant.value)
            )
        ).scalar_one()
        expected = env_value if override is None else override
        assert trust["retrieval"]["hybrid_retrieval_enabled"] is expected
    return probe()


@pytest.mark.parametrize("flag", ["query_rewriting", *NEW_FLAGS_090])
async def test_override_on_enables_a_flag_that_is_off_by_env(
    flag: str,
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = await _ask_with_override(
        flag=flag,
        env_value=False,
        override=True,
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    assert calls > 0


@pytest.mark.parametrize("flag", ["query_rewriting", *NEW_FLAGS_090])
async def test_override_off_disables_a_flag_that_is_on_by_env(
    flag: str,
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = await _ask_with_override(
        flag=flag,
        env_value=True,
        override=False,
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    assert calls == 0


@pytest.mark.parametrize("env_value", [False, True])
async def test_without_override_the_env_default_decides(
    env_value: bool,
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = await _ask_with_override(
        flag="query_rewriting",
        env_value=env_value,
        override=None,
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    assert (calls > 0) is env_value


async def test_new_flags_are_registered_with_env_defaults(db_session: AsyncSession) -> None:
    assert set(NEW_FLAGS_090) <= set(ALL_FLAG_NAMES)
    user, organization, _ = await _seed_principal(db_session)
    service = FeatureFlagService()
    listing = await service.list_flags(db_session, organization_id=organization.id)
    by_name = {flag.name: flag for flag in listing.flags}
    for name in NEW_FLAGS_090:
        assert by_name[name].env_default is getattr(settings, f"feature_enable_{name}")
        assert by_name[name].has_org_override is False
    result = await service.set_flag(
        db_session,
        organization_id=organization.id,
        flag_name="chat_tool_orchestration",
        enabled=True,
        reason=None,
        overridden_by_user_id=user.id,
    )
    assert result.flag.enabled is True and result.flag.has_org_override is True
    cleared = await service.clear_flag(
        db_session, organization_id=organization.id, flag_name="chat_tool_orchestration"
    )
    assert cleared.env_default is settings.feature_enable_chat_tool_orchestration
