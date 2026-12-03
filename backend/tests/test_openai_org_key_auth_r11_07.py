"""OpenAI rejects an organization key (1.1.0, R11-07).

A 401 from OpenAI must surface as ``ProviderAuthenticationError`` so the routed provider
marks the organization key invalid; a 403 stays a policy block and leaves the key usable.
These tests drive the real OpenAI adapters with fake SDK clients that raise SDK errors.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx
import pytest
from openai import AuthenticationError, PermissionDeniedError

from app.core.config import settings
from app.db.tenant_context import tenant_context_scope
from app.domains.ai.providers.client_cache import OrgProviderClients
from app.domains.ai.providers.errors import (
    ProviderAuthenticationError,
    ProviderPolicyBlockedError,
)
from app.domains.ai.providers.factory import ProviderFactory
from app.domains.ai.providers.openai.adapter import (
    OpenAIChatProvider,
    OpenAIEmbeddingProvider,
)
from app.domains.ai.providers.protocols import ChatCompletionRequest, EmbeddingRequest
from tests.test_provider_routing_r11_07 import FakeEmbedding, FakeResolver, FakeStreamingChat

ORG = UUID("00000000-0000-0000-0000-0000000000c1")
_REQ = httpx.Request("POST", "https://api.openai.test/v1/chat/completions")


def _status_error(cls: type[Exception], status: int) -> Exception:
    response = httpx.Response(status, request=_REQ)
    return cls("Incorrect API key provided: sk-org-secret", response=response, body=None)  # type: ignore[call-arg]


class _Raising:
    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    async def create(self, **kwargs: object) -> Any:
        self.calls += 1
        raise self.error


def _chat_client(error: Exception) -> Any:
    return SimpleNamespace(chat=SimpleNamespace(completions=_Raising(error)))


def _embedding_client(error: Exception) -> Any:
    return SimpleNamespace(embeddings=_Raising(error))


def _chat_req() -> ChatCompletionRequest:
    return ChatCompletionRequest(prompt="q", model="gpt-x", json_mode=False)


def _embed_req() -> EmbeddingRequest:
    return EmbeddingRequest(texts=["t"], model="m")


# --- adapter mapping ------------------------------------------------------------------------


async def test_openai_401_on_complete_stream_and_embed_is_an_auth_error() -> None:
    error = _status_error(AuthenticationError, 401)
    chat = OpenAIChatProvider(client=_chat_client(error), model_name="gpt-x")
    with pytest.raises(ProviderAuthenticationError) as caught:
        await chat.complete(_chat_req())
    assert caught.value.credential_invalid is True
    assert "sk-org-secret" not in str(caught.value)

    with pytest.raises(ProviderAuthenticationError) as streamed:
        async for _ in chat.stream(_chat_req()):
            pass
    assert "sk-org-secret" not in str(streamed.value)

    embed = OpenAIEmbeddingProvider(client=_embedding_client(error), model_name="m")
    with pytest.raises(ProviderAuthenticationError) as embedded:
        await embed.embed(_embed_req())
    assert "sk-org-secret" not in str(embedded.value)


async def test_openai_403_stays_a_policy_block_and_keeps_the_key() -> None:
    error = _status_error(PermissionDeniedError, 403)
    chat = OpenAIChatProvider(client=_chat_client(error), model_name="gpt-x")
    with pytest.raises(ProviderPolicyBlockedError) as caught:
        await chat.complete(_chat_req())
    assert not isinstance(caught.value, ProviderAuthenticationError)

    embed = OpenAIEmbeddingProvider(client=_embedding_client(error), model_name="m")
    with pytest.raises(ProviderPolicyBlockedError) as embedded:
        await embed.embed(_embed_req())
    assert not isinstance(embedded.value, ProviderAuthenticationError)
    assert "sk-org-secret" not in str(embedded.value)


# --- end to end through the routed provider ---------------------------------------------------


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")


def _routed_factory(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> tuple[ProviderFactory, FakeResolver, list[str]]:
    keys_built: list[str] = []

    def build(
        factory: ProviderFactory, provider: str, api_key: str, base_url: str | None = None
    ) -> OrgProviderClients:
        keys_built.append(api_key)
        return OrgProviderClients(
            chat=OpenAIChatProvider(client=_chat_client(error), model_name="gpt-x"),
            embedding=OpenAIEmbeddingProvider(client=_embedding_client(error), model_name="m"),
        )

    monkeypatch.setattr("app.domains.ai.providers.factory.build_org_clients", build)
    factory = ProviderFactory()
    resolver = FakeResolver()
    factory.resolver = resolver
    factory._chat_providers["openai"] = FakeStreamingChat("platform")
    factory._embedding_providers["openai"] = FakeEmbedding("platform")
    resolver.keys[ORG] = {"openai": (3, "sk-org-key")}
    return factory, resolver, keys_built


@pytest.mark.usefixtures("enabled")
async def test_openai_401_on_org_key_marks_it_invalid_and_drops_the_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, resolver, keys_built = _routed_factory(
        monkeypatch, _status_error(AuthenticationError, 401)
    )
    with tenant_context_scope(ORG), pytest.raises(ProviderAuthenticationError):
        await factory.get_chat_provider().complete(_chat_req())
    assert resolver.invalid == [(ORG, "openai", 3)]
    assert len(factory.client_cache) == 0
    assert keys_built == ["sk-org-key"]
    # No silent fallback to the platform key.
    assert factory._chat_providers["openai"].requests == []  # type: ignore[attr-defined]

    with tenant_context_scope(ORG), pytest.raises(ProviderAuthenticationError):
        await factory.get_embedding_provider().embed(_embed_req())
    assert resolver.invalid == [(ORG, "openai", 3), (ORG, "openai", 3)]
    assert len(factory.client_cache) == 0


@pytest.mark.usefixtures("enabled")
async def test_openai_403_on_org_key_does_not_mark_it_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, resolver, _ = _routed_factory(monkeypatch, _status_error(PermissionDeniedError, 403))
    with tenant_context_scope(ORG), pytest.raises(ProviderPolicyBlockedError):
        await factory.get_chat_provider().complete(_chat_req())
    assert resolver.invalid == []
    assert len(factory.client_cache) == 1
