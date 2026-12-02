"""Contract every chat provider adapter passes (R11-04).

Each adapter runs against recorded chat-completion responses in
``tests/fixtures/provider_contract`` through a fake client: no network. The contract:

- the legacy request (one prompt, one system message) keeps today's wire shape;
- every R11-04 field is accepted, and what the provider does not support natively (per its
  ``ProviderCapabilities``) is dropped, never an error;
- results carry text, tool calls, a provider-neutral stop reason, and cached tokens;
- SDK errors become provider-neutral errors without secrets.

The Anthropic and Gemini adapters do not speak this wire format; they run through the same
result-level contract in ``test_provider_contract_native.py``.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from openai import AuthenticationError
from openai.types.chat import ChatCompletion

from app.application.chat.pipeline.provider_proxies import _ChatCompletionProviderProxy
from app.domains.ai.providers import default_capability_registry
from app.domains.ai.providers.errors import ProviderError
from app.domains.ai.providers.local.adapter import OpenAICompatibleChatProvider
from app.domains.ai.providers.openai.adapter import OpenAIChatProvider
from app.domains.ai.providers.protocols import (
    CacheHint,
    ChatCompletionProvider,
    ChatCompletionRequest,
    ChatMessage,
    ContentPart,
    ProviderToolCall,
    ProviderToolSpec,
    ResponseSchema,
    StopReason,
)

pytestmark = [pytest.mark.asyncio]

_FIXTURES = Path(__file__).parent / "fixtures" / "provider_contract"
_SECRET = "sk-contract-secret-0123456789"


def _recorded(name: str) -> ChatCompletion:
    data = json.loads((_FIXTURES / f"openai_chat_{name}.json").read_text(encoding="utf-8"))
    return ChatCompletion.model_validate(data)


class _Completions:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


class _Chat:
    def __init__(self, completions: _Completions) -> None:
        self.completions = completions


class _Client:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.chat = _Chat(_Completions(response, error))

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.chat.completions.calls


AdapterBuilder = Callable[[_Client], ChatCompletionProvider]

# (adapter id, capability provider key, builder)
_ADAPTERS: list[tuple[str, str, AdapterBuilder]] = [
    ("openai", "openai", lambda c: OpenAIChatProvider(client=c, model_name="gpt-contract-1")),
    (
        "local",
        "local",
        lambda c: OpenAICompatibleChatProvider(client=c, model_name="local-contract"),
    ),
    ("proxy", "openai", lambda c: _ChatCompletionProviderProxy(lambda: c)),
]
_IDS = [adapter_id for adapter_id, _, _ in _ADAPTERS]
# Adapters that translate SDK errors (the proxy hands its injected client's errors through).
_TRANSLATING = [entry for entry in _ADAPTERS if entry[0] != "proxy"]

_SEARCH = ProviderToolSpec(
    name="search_documents",
    description="Search the organization's documents.",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}},
)
_SCHEMA = ResponseSchema(
    name="grounded_answer",
    schema={"type": "object", "properties": {"answer": {"type": "string"}}},
)


def _extended_request() -> ChatCompletionRequest:
    return ChatCompletionRequest(
        prompt="",
        model="contract-model",
        messages=[
            ChatMessage(
                role="user",
                content=(ContentPart(text="Context block"), ContentPart(text="Question?")),
            ),
            ChatMessage(
                role="assistant",
                tool_calls=(ProviderToolCall(id="call_1", name="search_documents"),),
            ),
            ChatMessage(role="tool", tool_call_id="call_1", content="three results"),
        ],
        tools=[_SEARCH],
        tool_choice="search_documents",
        cache_hints=[CacheHint(target="system"), CacheHint(target="message", message_index=0)],
        response_schema=_SCHEMA,
    )


@pytest.mark.parametrize(("adapter_id", "provider", "build"), _ADAPTERS, ids=_IDS)
async def test_legacy_request_returns_text_result(
    adapter_id: str, provider: str, build: AdapterBuilder
) -> None:
    client = _Client(_recorded("text"))
    result = await build(client).complete(ChatCompletionRequest(prompt="Q", model="m"))

    assert '"answer"' in result.content
    assert (result.prompt_tokens, result.completion_tokens) == (120, 18)
    assert result.tool_calls == ()
    assert result.stop_reason == StopReason.end_turn
    assert result.cached_input_tokens == 0
    assert result.cache_write_tokens == 0
    payload = client.calls[0]
    assert payload["response_format"] == {"type": "json_object"}
    assert "tools" not in payload
    assert all(isinstance(message["content"], str) for message in payload["messages"])


@pytest.mark.parametrize(("adapter_id", "provider", "build"), _ADAPTERS, ids=_IDS)
async def test_extended_request_sends_only_supported_parts(
    adapter_id: str, provider: str, build: AdapterBuilder
) -> None:
    caps = default_capability_registry.provider_capabilities(provider)
    client = _Client(_recorded("text"))
    result = await build(client).complete(_extended_request())

    assert result.stop_reason == StopReason.end_turn
    payload = client.calls[0]
    roles = [message["role"] for message in payload["messages"]]
    assert roles[0] == "system"
    assert ("tools" in payload) is caps.native_tools
    assert ("tool_choice" in payload) is caps.native_tools
    assert "cache_control" not in json.dumps(payload)
    fmt = payload["response_format"]
    if caps.json_schema_output:
        assert fmt["type"] == "json_schema"
        assert fmt["json_schema"]["name"] == "grounded_answer"
    else:
        assert fmt == {"type": "json_object"}
    if caps.native_tools:
        assert roles[1:] == ["user", "assistant", "tool"]
        assert payload["tool_choice"] == {
            "type": "function",
            "function": {"name": "search_documents"},
        }
        assert payload["messages"][2]["tool_calls"][0]["id"] == "call_1"
        assert payload["messages"][3]["tool_call_id"] == "call_1"
        assert payload["messages"][1]["content"][0] == {"type": "text", "text": "Context block"}
    else:
        assert roles[1:] == ["user", "assistant", "user"]
        assert "tool_calls" not in payload["messages"][2]
        assert payload["messages"][1]["content"] == "Context block\n\nQuestion?"
        assert payload["messages"][3]["content"] == "three results"


@pytest.mark.parametrize(("adapter_id", "provider", "build"), _ADAPTERS, ids=_IDS)
async def test_tool_calls_and_stop_reason_are_mapped(
    adapter_id: str, provider: str, build: AdapterBuilder
) -> None:
    client = _Client(_recorded("tool_calls"))
    result = await build(client).complete(_extended_request())

    assert result.content == ""
    assert result.stop_reason == StopReason.tool_use
    assert result.tool_calls == (
        ProviderToolCall(
            id="call_contract_1", name="search_documents", arguments='{"query": "retention"}'
        ),
        ProviderToolCall(id="call_contract_2", name="get_document", arguments="{}"),
    )


@pytest.mark.parametrize(("adapter_id", "provider", "build"), _ADAPTERS, ids=_IDS)
async def test_cached_tokens_and_length_stop_are_mapped(
    adapter_id: str, provider: str, build: AdapterBuilder
) -> None:
    result = await build(_Client(_recorded("cached"))).complete(
        ChatCompletionRequest(prompt="Q", cache_hints=[CacheHint(target="system")])
    )

    assert result.stop_reason == StopReason.max_tokens
    assert result.cached_input_tokens == result.cached_prompt_tokens == 1536
    assert result.cache_write_tokens == 0


@pytest.mark.parametrize(("adapter_id", "provider", "build"), _TRANSLATING, ids=_IDS[:2])
async def test_sdk_error_on_extended_request_is_safe(
    adapter_id: str, provider: str, build: AdapterBuilder
) -> None:
    response = httpx.Response(
        401, request=httpx.Request("POST", "http://provider.test/v1/chat/completions")
    )
    error = AuthenticationError(f"Incorrect API key {_SECRET}", response=response, body=None)

    with pytest.raises(ProviderError) as caught:
        await build(_Client(error=error)).complete(_extended_request())

    assert _SECRET not in str(caught.value)
    assert "Context block" not in str(caught.value)


async def _empty_stream() -> AsyncIterator[Any]:
    return
    yield  # pragma: no cover - makes this an async generator


async def test_openai_stream_sends_schema_but_no_native_tools() -> None:
    client = _Client(_empty_stream())
    provider = OpenAIChatProvider(client=client, model_name="gpt-contract-1")

    chunks = [chunk async for chunk in provider.stream(_extended_request())]

    assert chunks == []
    payload = client.calls[0]
    assert payload["stream"] is True
    # Tool-call deltas are not surfaced on the stream yet, so no tools are offered.
    assert "tools" not in payload and "tool_choice" not in payload
    assert [message["role"] for message in payload["messages"]][-1] == "user"
    assert payload["response_format"]["type"] == "json_schema"


async def test_proxy_stream_sends_no_native_tools() -> None:
    client = _Client(_empty_stream())
    proxy = _ChatCompletionProviderProxy(lambda: client)

    chunks = [chunk async for chunk in proxy.stream(_extended_request())]

    assert chunks == []
    payload = client.calls[0]
    assert payload["stream"] is True
    assert "tools" not in payload and "tool_choice" not in payload


async def test_local_stream_sends_no_native_tools() -> None:
    client = _Client(_empty_stream())
    provider = OpenAICompatibleChatProvider(client=client, model_name="local-contract")

    chunks = [chunk async for chunk in provider.stream(_extended_request())]

    assert chunks == []
    assert "tools" not in client.calls[0]


@pytest.mark.parametrize(("adapter_id", "provider", "build"), _ADAPTERS, ids=_IDS)
async def test_tools_with_default_json_mode_are_not_forced_to_json_text(
    adapter_id: str, provider: str, build: AdapterBuilder
) -> None:
    caps = default_capability_registry.provider_capabilities(provider)
    client = _Client(_recorded("tool_calls"))
    request = ChatCompletionRequest(prompt="Q", tools=[_SEARCH], tool_choice="auto")
    assert request.json_mode is True

    result = await build(client).complete(request)

    assert result.stop_reason == StopReason.tool_use
    payload = client.calls[0]
    if caps.native_tools:
        assert payload["tools"][0]["function"]["name"] == "search_documents"
        assert "response_format" not in payload
    else:
        assert payload["response_format"] == {"type": "json_object"}


async def test_local_response_schema_without_json_mode_still_asks_for_json() -> None:
    client = _Client(_recorded("text"))
    provider = OpenAICompatibleChatProvider(client=client, model_name="local-contract")

    await provider.complete(
        ChatCompletionRequest(prompt="Q", json_mode=False, response_schema=_SCHEMA)
    )

    assert client.calls[0]["response_format"] == {"type": "json_object"}


async def test_proxy_legacy_request_keeps_single_system_message() -> None:
    client = _Client(_recorded("text"))
    proxy = _ChatCompletionProviderProxy(lambda: client)

    await proxy.complete(ChatCompletionRequest(prompt="Q", system_message="S", model="m"))

    assert client.calls[0]["messages"] == [{"role": "system", "content": "S\n\nQ"}]
