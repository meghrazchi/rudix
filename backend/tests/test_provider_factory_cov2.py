"""Coverage round 2 for ProviderFactory (local providers, missing configuration, caching)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.domains.ai.providers.errors import ProviderUnavailableError
from app.domains.ai.providers.factory import ProviderFactory, UnknownProviderError
from app.domains.ai.providers.local.adapter import OpenAICompatibleChatProvider
from app.domains.ai.providers.local.embedding_adapter import OpenAICompatibleEmbeddingProvider
from app.domains.ai.providers.openai.adapter import OpenAIChatProvider, OpenAIEmbeddingProvider
from app.domains.ai.providers.resilience import ResilientChatProvider


def test_openai_providers_require_an_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "openai_api_key", None)
    factory = ProviderFactory()
    with pytest.raises(ProviderUnavailableError, match="OPENAI_API_KEY"):
        factory.get_chat_provider("openai")
    with pytest.raises(ProviderUnavailableError, match="OPENAI_API_KEY"):
        factory.get_embedding_provider("openai")
    # a failed build is not cached
    assert factory._chat_providers == {}
    assert factory._embedding_providers == {}


def test_openai_providers_use_configured_models(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "openai_api_key", SecretStr("sk-unit"))
    monkeypatch.setattr(settings, "openai_llm_model", "unit-llm")
    monkeypatch.setattr(settings, "openai_embedding_model", "unit-embed")
    factory = ProviderFactory()
    chat = factory.get_chat_provider(" OpenAI ")
    assert isinstance(chat, ResilientChatProvider)
    assert isinstance(chat.inner, OpenAIChatProvider)
    assert chat.provider_key == "openai"
    embedding = factory.get_embedding_provider("openai")
    assert isinstance(embedding, OpenAIEmbeddingProvider)
    assert factory.get_embedding_provider("OPENAI") is embedding


def test_local_chat_provider_requires_base_url_and_honours_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "local_llm_base_url", None)
    with pytest.raises(ProviderUnavailableError, match="LOCAL_LLM_BASE_URL"):
        ProviderFactory().get_chat_provider("local")

    monkeypatch.setattr(settings, "local_llm_base_url", "http://localhost:11434/v1")
    monkeypatch.setattr(settings, "local_llm_model", "llama-test")
    monkeypatch.setattr(settings, "local_llm_json_mode_enabled", False)
    for api_key in (None, SecretStr("local-secret")):
        monkeypatch.setattr(settings, "local_llm_api_key", api_key)
        chat = ProviderFactory().get_chat_provider("local")
        assert isinstance(chat, ResilientChatProvider)
        assert isinstance(chat.inner, OpenAICompatibleChatProvider)
        assert chat._model_name == "llama-test"


def test_local_embedding_provider_requires_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "local_embedding_base_url", None)
    with pytest.raises(ProviderUnavailableError, match="LOCAL_EMBEDDING_BASE_URL"):
        ProviderFactory().get_embedding_provider("local")

    monkeypatch.setattr(settings, "local_embedding_base_url", "http://localhost:11434/v1")
    monkeypatch.setattr(settings, "local_embedding_model", "embed-test")
    for api_key in (None, SecretStr("local-secret")):
        monkeypatch.setattr(settings, "local_embedding_api_key", api_key)
        provider = ProviderFactory().get_embedding_provider("local")
        assert isinstance(provider, OpenAICompatibleEmbeddingProvider)


def test_unknown_keys_and_resilient_wrapper_handling() -> None:
    factory = ProviderFactory()
    with pytest.raises(UnknownProviderError, match="chat provider registered for key 'ghost'"):
        factory.get_chat_provider("ghost")
    with pytest.raises(UnknownProviderError, match="embedding provider registered"):
        factory.get_embedding_provider("ghost")

    class _Inner:
        _model_name = "inner-model"

    inner: Any = _Inner()
    factory._chat_providers["stub"] = inner
    wrapper = factory.get_chat_provider("stub")
    assert isinstance(wrapper, ResilientChatProvider)
    assert wrapper.inner is inner
    assert factory.get_chat_provider("stub") is wrapper  # the wrapper is reused

    replacement: Any = _Inner()
    factory._chat_providers["stub"] = replacement
    rebuilt = factory.get_chat_provider("stub")
    assert rebuilt is not wrapper
    assert rebuilt.inner is replacement

    already = ResilientChatProvider(inner, "pre")
    factory._chat_providers["pre"] = already
    assert factory.get_chat_provider("pre") is already
