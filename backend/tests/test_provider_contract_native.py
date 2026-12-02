"""Provider-neutral contract for the native-SDK chat adapters (R11-04, R11-05, R11-06).

``test_provider_contract.py`` checks the OpenAI-wire adapters, including their request
payloads. The Anthropic and Gemini adapters speak other wire formats (their payload mapping
is covered in ``test_anthropic_adapter.py`` and ``test_gemini_adapter.py``), so this module
runs them through the same result-level contract over their recorded fixtures in
``tests/fixtures/provider_contract``, with fake clients and no network:

- the legacy request (one prompt) returns text, token counts and ``end_turn``;
- every R11-04 field is accepted and never an error;
- tool calls come back with a provider-neutral ``tool_use`` stop reason;
- cached tokens and a length stop are mapped;
- SDK errors become provider-neutral errors without secrets or prompt text.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest
from anthropic.types import Message
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.domains.ai.providers.anthropic.adapter import AnthropicChatProvider
from app.domains.ai.providers.errors import ProviderError
from app.domains.ai.providers.gemini.adapter import GeminiChatProvider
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


def _load(name: str) -> Any:
    return json.loads((_FIXTURES / f"{name}.json").read_text("utf-8"))


class _Endpoint:
    """One fake SDK method: records its keyword arguments, returns or raises."""

    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


def _anthropic(endpoint: _Endpoint) -> ChatCompletionProvider:
    client = SimpleNamespace(messages=SimpleNamespace(create=endpoint))
    return AnthropicChatProvider(
        client=client,  # type: ignore[arg-type]
        model_name="claude-contract-1",
        max_output_tokens=2048,
    )


def _gemini(endpoint: _Endpoint) -> ChatCompletionProvider:
    client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=endpoint)))
    return GeminiChatProvider(client=client, model_name="gemini-contract-1")  # type: ignore[arg-type]


def _anthropic_auth_error() -> Exception:
    response = httpx.Response(
        401, request=httpx.Request("POST", "https://provider.test/v1/messages")
    )
    body = {"type": "error", "error": {"type": "authentication_error", "message": _SECRET}}
    return anthropic.AuthenticationError(
        f"invalid x-api-key {_SECRET}", response=response, body=body
    )


def _gemini_auth_error() -> Exception:
    body = {"error": {"code": 401, "message": f"API key {_SECRET}", "status": "UNAUTHENTICATED"}}
    return genai_errors.ClientError(401, body, None)


@dataclass(frozen=True)
class _Adapter:
    build: Callable[[_Endpoint], ChatCompletionProvider]
    # fixture kind ("text", "tool_calls", "cached") -> recorded SDK response
    recorded: Callable[[str], Any]
    auth_error: Callable[[], Exception]


_ANTHROPIC_FIXTURES = {"text": "text", "tool_calls": "tool_use", "cached": "cached"}
_GEMINI_FIXTURES = {"text": "text", "tool_calls": "function_call", "cached": "cached"}

_ADAPTERS: dict[str, _Adapter] = {
    "anthropic": _Adapter(
        build=_anthropic,
        recorded=lambda kind: Message.model_validate(
            _load(f"anthropic_message_{_ANTHROPIC_FIXTURES[kind]}")
        ),
        auth_error=_anthropic_auth_error,
    ),
    "gemini": _Adapter(
        build=_gemini,
        recorded=lambda kind: genai_types.GenerateContentResponse.model_validate(
            _load(f"gemini_response_{_GEMINI_FIXTURES[kind]}")
        ),
        auth_error=_gemini_auth_error,
    ),
}
_IDS = list(_ADAPTERS)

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


@pytest.mark.parametrize("adapter_id", _IDS)
async def test_legacy_request_returns_text_result(adapter_id: str) -> None:
    adapter = _ADAPTERS[adapter_id]
    endpoint = _Endpoint(adapter.recorded("text"))

    result = await adapter.build(endpoint).complete(ChatCompletionRequest(prompt="Q", model="m"))

    assert '"answer"' in result.content
    assert result.prompt_tokens == 120
    # Gemini counts thinking tokens as output, so the output count can be higher.
    assert result.completion_tokens >= 18
    assert result.tool_calls == ()
    assert result.stop_reason == StopReason.end_turn
    assert result.cached_input_tokens == 0
    assert len(endpoint.calls) == 1


@pytest.mark.parametrize("adapter_id", _IDS)
async def test_extended_request_is_accepted(adapter_id: str) -> None:
    adapter = _ADAPTERS[adapter_id]
    endpoint = _Endpoint(adapter.recorded("text"))

    result = await adapter.build(endpoint).complete(_extended_request())

    assert result.stop_reason == StopReason.end_turn
    assert '"answer"' in result.content
    assert len(endpoint.calls) == 1


@pytest.mark.parametrize("adapter_id", _IDS)
async def test_tool_calls_and_stop_reason_are_mapped(adapter_id: str) -> None:
    adapter = _ADAPTERS[adapter_id]

    result = await adapter.build(_Endpoint(adapter.recorded("tool_calls"))).complete(
        _extended_request()
    )

    assert result.stop_reason == StopReason.tool_use
    assert len(result.tool_calls) == 2
    first = result.tool_calls[0]
    assert first.id
    assert first.name == "search_documents"
    assert json.loads(first.arguments) == {"query": "retention"}
    assert all(call.id for call in result.tool_calls)


@pytest.mark.parametrize("adapter_id", _IDS)
async def test_cached_tokens_and_length_stop_are_mapped(adapter_id: str) -> None:
    adapter = _ADAPTERS[adapter_id]

    result = await adapter.build(_Endpoint(adapter.recorded("cached"))).complete(
        ChatCompletionRequest(prompt="Q", cache_hints=[CacheHint(target="system")])
    )

    assert result.stop_reason == StopReason.max_tokens
    assert result.cached_input_tokens == result.cached_prompt_tokens == 1536


@pytest.mark.parametrize("adapter_id", _IDS)
async def test_sdk_error_on_extended_request_is_safe(adapter_id: str) -> None:
    adapter = _ADAPTERS[adapter_id]

    with pytest.raises(ProviderError) as caught:
        await adapter.build(_Endpoint(error=adapter.auth_error())).complete(_extended_request())

    assert _SECRET not in str(caught.value)
    assert "Context block" not in str(caught.value)
