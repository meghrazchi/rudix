"""Platform-default chat model per provider (R11-05): with no model profile, a provider is
never sent another provider's model name."""

from __future__ import annotations

import pytest

from app.api import health
from app.core.config import settings
from app.domains.ai.profile import service
from app.domains.ai.profile.schemas import TaskType
from app.domains.ai.providers.factory import default_chat_model_name
from app.domains.chat.services.aux_llm import resolve_aux_route
from app.domains.chat.services.llm_service import LLMService
from app.workers.evaluation import config as eval_config


@pytest.fixture(autouse=True)
def _models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "openai_llm_model", "gpt-unit")
    monkeypatch.setattr(settings, "anthropic_llm_model", "claude-unit")
    monkeypatch.setattr(settings, "local_llm_model", "")


def test_default_model_follows_the_provider_key(monkeypatch: pytest.MonkeyPatch) -> None:
    assert default_chat_model_name("openai") == "gpt-unit"
    assert default_chat_model_name(" Anthropic ") == "claude-unit"
    assert default_chat_model_name("local") == "gpt-unit"
    monkeypatch.setattr(settings, "local_llm_model", "llama-unit")
    assert default_chat_model_name("local") == "llama-unit"


def test_default_model_uses_the_default_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "anthropic")
    assert default_chat_model_name() == "claude-unit"
    assert LLMService().model_name == "claude-unit"
    assert LLMService(model_name="claude-other").model_name == "claude-other"

    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    assert LLMService().model_name == "gpt-unit"


def test_profile_env_default_uses_the_anthropic_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "anthropic")

    resolved = service._env_default_for_task(TaskType.chat)

    assert resolved.provider_type == "anthropic"
    assert resolved.base_model == "claude-unit"


def test_aux_route_without_profile_uses_the_anthropic_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "anthropic")

    route = resolve_aux_route(None)

    assert route.provider_key is None
    assert route.reported_provider_key == "anthropic"
    assert route.model_name == "claude-unit"

    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    assert resolve_aux_route(None).model_name == "gpt-unit"


def test_evaluation_config_default_model_uses_the_anthropic_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "anthropic")

    assert eval_config._parse_run_config({}).model_name == "claude-unit"
    assert eval_config._parse_run_config({"model_name": "claude-x"}).model_name == "claude-x"


def test_health_reports_the_provider_default_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "anthropic")
    monkeypatch.setattr(settings, "feature_enable_llm", True)

    assert health._openai_configuration_health().metadata["llm_model"] == "claude-unit"

    monkeypatch.setattr(settings, "anthropic_llm_model", " ")
    assert health._openai_configuration_health().detail in {
        "openai_model_missing",
        "openai_api_key_missing",
    }
