"""R12-02: auxiliary stages run on the ``utility`` profile, falling back to ``chat``."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

import pytest
import pytest_asyncio
from chat_aux_support import (
    AUX_RESPONDERS,
    ask_aux_questions,
    enable_all_aux_stages,
    install_chat_provider,
)
from chat_golden_providers import RecordingChatProvider
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from test_ai_profile_service_cov2 import _upsert
from test_chat_query_api import chat_query_client  # noqa: F401  (pytest fixture re-export)
from test_credential_resolver_r11_07 import _state

from app.application.chat.pipeline.aux_profile import aux_profile
from app.core.config import Settings, settings
from app.domains.admin.schemas.governance import ProviderSecurityPolicy
from app.domains.ai.profile import service
from app.domains.ai.profile.schemas import ProfileSource, TaskType
from app.domains.ai.profile.service import ProviderNotAllowedError, check_provider_governance
from app.domains.ai.providers.credential_resolver import select_credential
from app.domains.chat.services.aux_stage_routing import (
    parse_stage_task_types,
    profile_for_stage,
    task_type_for_stage,
)
from app.models import Organization
from app.models.governance import OrganizationGovernancePolicy

CHAT_MODEL = "chat-model-r1202"
UTILITY_MODEL = "utility-model-r1202"


@pytest_asyncio.fixture
async def two_orgs(db_session: AsyncSession) -> tuple[UUID, UUID]:
    first = Organization(name="util-a", slug="util-a")
    second = Organization(name="util-b", slug="util-b")
    db_session.add_all([first, second])
    await db_session.flush()
    return first.id, second.id


def test_parse_stage_task_types_accepts_pairs_and_blank() -> None:
    assert parse_stage_task_types("") == {}
    assert parse_stage_task_types(" verifier = chat , Rewrite=utility,") == {
        "verifier": "chat",
        "rewrite": "utility",
    }


@pytest.mark.parametrize("raw", ["verifier", "unknown=chat", "verifier=agentic", "=chat"])
def test_parse_stage_task_types_rejects_bad_input(raw: str) -> None:
    with pytest.raises(ValueError, match="AUX_STAGE_TASK_TYPES"):
        parse_stage_task_types(raw)


def test_settings_validate_override_at_startup() -> None:
    with pytest.raises(ValidationError):
        Settings(aux_stage_task_types="verifier=bogus")  # type: ignore[call-arg]
    assert Settings(aux_stage_task_types=" verifier=chat ").aux_stage_task_types == "verifier=chat"


def test_task_type_for_stage_defaults_to_utility_and_honours_overrides() -> None:
    assert task_type_for_stage("rerank", "") == "utility"
    assert task_type_for_stage("verifier", "verifier=chat") == "chat"
    assert task_type_for_stage("rerank", "verifier=chat") == "utility"
    with pytest.raises(ValueError, match="unknown auxiliary stage"):
        task_type_for_stage("answer", "")


def test_profile_for_stage_picks_profile_and_falls_back_to_chat() -> None:
    assert profile_for_stage("rewrite", chat="c", utility="u", overrides="") == "u"
    assert profile_for_stage("rewrite", chat="c", utility=None, overrides="") == "c"
    assert profile_for_stage("rewrite", chat="c", utility="u", overrides="rewrite=chat") == "c"
    assert profile_for_stage("rewrite", chat=None, utility=None, overrides="") is None


def test_aux_profile_reads_the_context_and_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = SimpleNamespace(config=SimpleNamespace(chat_profile="chat", utility_profile="util"))
    monkeypatch.setattr(settings, "aux_stage_task_types", "conflict=chat")
    assert aux_profile(ctx, "conflict") == "chat"  # type: ignore[arg-type]
    assert aux_profile(ctx, "refiner") == "util"  # type: ignore[arg-type]


def test_utility_env_default_follows_chat_until_a_deployment_model_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "")
    monkeypatch.setattr(settings, "utility_llm_model", "")
    chat = service._env_default_for_task(TaskType.chat)
    utility = service._env_default_for_task(TaskType.utility)
    assert (utility.provider_type, utility.base_model) == (chat.provider_type, chat.base_model)
    assert utility.task_type == TaskType.utility

    monkeypatch.setattr(settings, "utility_llm_provider", "local")
    monkeypatch.setattr(settings, "utility_llm_model", "tiny")
    cheap = service._env_default_for_task(TaskType.utility)
    assert (cheap.provider_type, cheap.base_model) == ("local", "tiny")


@pytest.mark.asyncio
async def test_utility_profile_falls_back_to_chat_profile_when_unset(
    db_session: AsyncSession,
    two_orgs: tuple[UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "")
    monkeypatch.setattr(settings, "utility_llm_model", "")
    org_a, _ = two_orgs
    await _upsert(db_session, org_a, base_model=CHAT_MODEL)
    chat = await service.resolve_task_profile(
        db_session, organization_id=org_a, task_type=TaskType.chat
    )
    utility = await service.resolve_utility_profile_cached(
        db_session, organization_id=org_a, chat_profile=chat
    )
    assert utility.task_type == TaskType.utility
    assert utility.base_model == CHAT_MODEL


@pytest.mark.asyncio
async def test_org_utility_profile_wins_and_is_isolated_per_organization(
    db_session: AsyncSession,
    two_orgs: tuple[UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "")
    monkeypatch.setattr(settings, "utility_llm_model", "")
    org_a, org_b = two_orgs
    await _upsert(db_session, org_a, task_type=TaskType.utility, base_model=UTILITY_MODEL)
    chat_b = await service.resolve_task_profile(
        db_session, organization_id=org_b, task_type=TaskType.chat
    )
    utility_a = await service.resolve_utility_profile_cached(
        db_session, organization_id=org_a, chat_profile=chat_b
    )
    utility_b = await service.resolve_utility_profile_cached(
        db_session, organization_id=org_b, chat_profile=chat_b
    )
    assert utility_a.base_model == UTILITY_MODEL
    assert utility_a.source == ProfileSource.org_profile
    assert (
        utility_b.base_model == chat_b.base_model
    )  # organization B never sees organization A's utility model


@pytest.mark.asyncio
async def test_deployment_utility_model_applies_when_org_has_none(
    db_session: AsyncSession,
    two_orgs: tuple[UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_model", UTILITY_MODEL)
    _, org_b = two_orgs
    chat = await service.resolve_task_profile(
        db_session, organization_id=org_b, task_type=TaskType.chat
    )
    utility = await service.resolve_utility_profile_cached(
        db_session, organization_id=org_b, chat_profile=chat
    )
    assert utility.base_model == UTILITY_MODEL
    assert utility.source == ProfileSource.env_default


@pytest.mark.asyncio
async def test_effective_policy_lists_the_utility_task(
    db_session: AsyncSession, two_orgs: tuple[UUID, UUID]
) -> None:
    policy = await service.resolve_effective_policy(db_session, organization_id=two_orgs[0])
    assert TaskType.utility in {p.task_type for p in policy.profiles}


def test_governance_still_applies_to_the_utility_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "openai")
    utility = service._env_default_for_task(TaskType.utility)
    with pytest.raises(ProviderNotAllowedError):
        check_provider_governance(utility, ProviderSecurityPolicy(local_only_mode=True))


def _models_by_kind(provider: RecordingChatProvider) -> dict[str, set[str]]:
    kinds: dict[str, set[str]] = {}
    for kind, request in provider.calls:
        kinds.setdefault(kind, set()).add(request.model)
    return kinds


@pytest.mark.asyncio
async def test_pipeline_routes_helper_stages_to_utility_model(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "local")
    monkeypatch.setattr(settings, "local_llm_model", CHAT_MODEL)
    monkeypatch.setattr(settings, "utility_llm_model", UTILITY_MODEL)
    monkeypatch.setattr(settings, "aux_stage_task_types", "verifier=chat")
    enable_all_aux_stages(monkeypatch)
    provider = RecordingChatProvider(responders=AUX_RESPONDERS)
    install_chat_provider(monkeypatch, provider, provider_key="local")

    await ask_aux_questions(client=chat_query_client, db_session=db_session, provider=provider)

    models = _models_by_kind(provider)
    for helper in ("rewrite", "rerank", "conflict", "refiner"):
        assert models[helper] == {UTILITY_MODEL}, (helper, models)
    assert models["answer"] == {CHAT_MODEL}
    assert models["verifier"] == {CHAT_MODEL}  # pinned back to chat by AUX_STAGE_TASK_TYPES
    assert models["tree_search"] == {CHAT_MODEL}


@pytest.mark.asyncio
async def test_pipeline_uses_chat_model_when_no_utility_model_is_set(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "local")
    monkeypatch.setattr(settings, "local_llm_model", CHAT_MODEL)
    monkeypatch.setattr(settings, "utility_llm_provider", "")
    monkeypatch.setattr(settings, "utility_llm_model", "")
    monkeypatch.setattr(settings, "aux_stage_task_types", "")
    enable_all_aux_stages(monkeypatch)
    provider = RecordingChatProvider(responders=AUX_RESPONDERS)
    install_chat_provider(monkeypatch, provider, provider_key="local")

    await ask_aux_questions(client=chat_query_client, db_session=db_session, provider=provider)

    assert {m for models in _models_by_kind(provider).values() for m in models} == {CHAT_MODEL}


def test_utility_provider_without_model_uses_that_providers_default_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    monkeypatch.setattr(settings, "openai_llm_model", "gpt-chat")
    monkeypatch.setattr(settings, "anthropic_llm_model", "claude-helper")
    monkeypatch.setattr(settings, "utility_llm_provider", "anthropic")
    monkeypatch.setattr(settings, "utility_llm_model", "")
    utility = service._env_default_for_task(TaskType.utility)
    assert (utility.provider_type, utility.base_model) == ("anthropic", "claude-helper")
    monkeypatch.setattr(settings, "utility_llm_model", "claude-tiny")
    monkeypatch.setattr(settings, "gemini_llm_model", "gemini-helper")
    monkeypatch.setattr(settings, "utility_llm_provider", "gemini")
    monkeypatch.setattr(settings, "utility_llm_model", "")
    assert service._env_default_for_task(TaskType.utility).base_model == "gemini-helper"
    monkeypatch.setattr(settings, "utility_llm_provider", "anthropic")
    monkeypatch.setattr(settings, "utility_llm_model", "claude-tiny")
    assert service._env_default_for_task(TaskType.utility).base_model == "claude-tiny"


def test_utility_provider_is_validated_at_startup() -> None:
    with pytest.raises(ValidationError, match="utility_llm_provider must be one of"):
        Settings(utility_llm_provider="bogus")  # type: ignore[call-arg]
    with pytest.raises(ValidationError, match="API key is required"):
        Settings(  # type: ignore[call-arg]
            utility_llm_provider="anthropic", feature_enable_llm=True, anthropic_api_key=None
        )
    assert Settings(utility_llm_provider="local").utility_llm_provider == "local"  # type: ignore[call-arg]


def test_governance_blocks_the_utility_provider_on_the_resolver_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "anthropic")
    utility = service._env_default_for_task(TaskType.utility)
    with pytest.raises(ProviderNotAllowedError):
        select_credential(
            _state(provider_security=ProviderSecurityPolicy(local_only_mode=True)),
            utility.provider_type,
        )


@pytest.mark.asyncio
async def test_effective_policy_utility_follows_org_chat_profile_like_the_pipeline(
    db_session: AsyncSession,
    two_orgs: tuple[UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "")
    monkeypatch.setattr(settings, "utility_llm_model", "")
    org_a, _ = two_orgs
    await _upsert(db_session, org_a, base_model=CHAT_MODEL)
    policy = await service.resolve_effective_policy(db_session, organization_id=org_a)
    shown = next(p for p in policy.profiles if p.task_type == TaskType.utility)
    chat = await service.resolve_task_profile(
        db_session, organization_id=org_a, task_type=TaskType.chat
    )
    used = await service.resolve_utility_profile_cached(
        db_session, organization_id=org_a, chat_profile=chat
    )
    assert shown.base_model == used.base_model == CHAT_MODEL
    assert shown.provider_type == used.provider_type


@pytest.mark.asyncio
async def test_deployment_utility_default_yields_to_chat_when_policy_blocks_it(
    db_session: AsyncSession,
    two_orgs: tuple[UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "anthropic")
    monkeypatch.setattr(settings, "utility_llm_model", UTILITY_MODEL)
    org_a, org_b = two_orgs
    db_session.add(OrganizationGovernancePolicy(organization_id=org_a, local_only_mode=True))
    db_session.add(
        OrganizationGovernancePolicy(
            organization_id=org_b, allowed_provider_profiles_json=["openai"]
        )
    )
    await db_session.flush()
    for org in (org_a, org_b):
        await _upsert(db_session, org, provider_type="local", base_model=CHAT_MODEL)
        chat = await service.resolve_task_profile(
            db_session, organization_id=org, task_type=TaskType.chat
        )
        used = await service.resolve_utility_profile_cached(
            db_session, organization_id=org, chat_profile=chat
        )
        assert (used.provider_type, used.base_model) == ("local", CHAT_MODEL)
        assert used.task_type == TaskType.utility


@pytest.mark.asyncio
async def test_deployment_utility_default_kept_when_policy_allows_it(
    db_session: AsyncSession,
    two_orgs: tuple[UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "utility_llm_provider", "anthropic")
    monkeypatch.setattr(settings, "utility_llm_model", UTILITY_MODEL)
    org_a, org_b = two_orgs
    db_session.add(
        OrganizationGovernancePolicy(
            organization_id=org_a, allowed_provider_profiles_json=["anthropic"]
        )
    )
    await db_session.flush()
    for org in (org_a, org_b):  # org_b has no policy row at all
        chat = await service.resolve_task_profile(
            db_session, organization_id=org, task_type=TaskType.chat
        )
        used = await service.resolve_utility_profile_cached(
            db_session, organization_id=org, chat_profile=chat
        )
        assert (used.provider_type, used.base_model) == ("anthropic", UTILITY_MODEL)


@pytest.mark.asyncio
async def test_pipeline_keeps_helpers_on_chat_model_under_local_only_policy(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "local")
    monkeypatch.setattr(settings, "local_llm_model", CHAT_MODEL)
    monkeypatch.setattr(settings, "utility_llm_provider", "anthropic")
    monkeypatch.setattr(settings, "utility_llm_model", UTILITY_MODEL)
    monkeypatch.setattr(settings, "aux_stage_task_types", "")
    enable_all_aux_stages(monkeypatch)
    provider = RecordingChatProvider(responders=AUX_RESPONDERS)
    install_chat_provider(monkeypatch, provider, provider_key="local")
    real = service._load_provider_policy

    async def local_only(db: AsyncSession, organization_id: UUID) -> ProviderSecurityPolicy:
        assert isinstance(await real(db, organization_id), ProviderSecurityPolicy)
        return ProviderSecurityPolicy(local_only_mode=True)

    monkeypatch.setattr(service, "_load_provider_policy", local_only)

    await ask_aux_questions(client=chat_query_client, db_session=db_session, provider=provider)

    assert {m for models in _models_by_kind(provider).values() for m in models} == {CHAT_MODEL}
