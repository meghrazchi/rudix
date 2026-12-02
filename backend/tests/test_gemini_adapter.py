"""GeminiChatProvider (R11-06): request mapping, results, usage, function calls, streaming.

Runs against recorded ``generate_content`` responses and stream chunks in
``tests/fixtures/provider_contract`` through a fake client: no network.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai import types

from app.core.metrics import LLM_CACHED_PROMPT_TOKENS_TOTAL
from app.domains.ai.providers import default_capability_registry
from app.domains.ai.providers.errors import ProviderContentFilterError
from app.domains.ai.providers.gemini.adapter import GeminiChatProvider
from app.domains.ai.providers.gemini.streaming import parse_stream_chunk
from app.domains.ai.providers.gemini.wire import (
    JSON_INSTRUCTION,
    JSON_MIME_TYPE,
    SYNTHETIC_CALL_ID_PREFIX,
    WireOptions,
    WirePayload,
    build_payload,
    normalize_stop_reason,
    parse_response,
    usage_counts,
)
from app.domains.ai.providers.protocols import (
    CacheHint,
    ChatCompletionRequest,
    ChatMessage,
    ContentPart,
    InvalidChatRequestError,
    ProviderToolCall,
    ProviderToolSpec,
    ResponseSchema,
    StopReason,
)
from app.domains.ai.providers.resilience import ResilientChatProvider

_FIXTURES = Path(__file__).parent / "fixtures" / "provider_contract"


def _recorded(name: str) -> types.GenerateContentResponse:
    data = json.loads((_FIXTURES / f"gemini_response_{name}.json").read_text("utf-8"))
    return types.GenerateContentResponse.model_validate(data)


def _recorded_stream() -> list[types.GenerateContentResponse]:
    raw = json.loads((_FIXTURES / "gemini_stream_text.json").read_text("utf-8"))
    return [types.GenerateContentResponse.model_validate(item) for item in raw]


class _FakeStream:
    def __init__(self, items: list[Any], error: Exception | None = None) -> None:
        self._items = items
        self._error = error
        self.closed = False

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for item in self._items:
            yield item
        if self._error is not None:
            raise self._error

    async def aclose(self) -> None:
        self.closed = True


class _Models:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict[str, Any]] = []

    async def _respond(self, kwargs: dict[str, Any]) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response

    async def generate_content(self, **kwargs: Any) -> Any:
        return await self._respond(kwargs)

    async def generate_content_stream(self, **kwargs: Any) -> Any:
        return await self._respond(kwargs)

    async def embed_content(self, **kwargs: Any) -> Any:
        return await self._respond(kwargs)


class _Client:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.aio = SimpleNamespace(models=_Models(response, error))

    @property
    def calls(self) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = self.aio.models.calls
        return calls


def _payload(request: ChatCompletionRequest, *, streaming: bool = False) -> WirePayload:
    return build_payload(request, model="gemini-unit", options=WireOptions(streaming=streaming))


_SEARCH = ProviderToolSpec(
    name="search_documents",
    description="Search the corpus.",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}},
)
_POLICY = ProviderToolSpec(name="get_policy")


# --- request mapping --------------------------------------------------------------------


def test_legacy_request_sends_system_instruction_and_json_mime_type() -> None:
    payload = _payload(ChatCompletionRequest(prompt="What is the retention period?"))

    assert payload.model == "gemini-unit"
    assert payload.contents == [
        {"role": "user", "parts": [{"text": "What is the retention period?"}]}
    ]
    assert payload.config == {
        "system_instruction": "Answer questions only from retrieved document context.",
        "response_mime_type": JSON_MIME_TYPE,
    }
    assert payload.kwargs == {
        "model": "gemini-unit",
        "contents": payload.contents,
        "config": payload.config,
    }


def test_plain_text_request_without_system_sends_no_config() -> None:
    payload = _payload(ChatCompletionRequest(prompt="Hi", json_mode=False, system_message=""))

    assert payload.config == {}


def test_sampling_and_max_tokens_are_sent_only_when_asked() -> None:
    request = ChatCompletionRequest(prompt="Q", json_mode=False, temperature=0.2, max_tokens=64)

    default = build_payload(request, model="m", options=WireOptions())
    sampled = build_payload(request, model="m", options=WireOptions(send_sampling_params=True))

    assert default.config["max_output_tokens"] == 64
    assert "temperature" not in default.config
    assert sampled.config["temperature"] == 0.2


def test_conversation_maps_roles_system_messages_and_content_parts() -> None:
    request = ChatCompletionRequest(
        prompt="",
        json_mode=False,
        system_message="Base rules.",
        messages=[
            ChatMessage(role="user", content=(ContentPart("Part one."), ContentPart("Two."))),
            ChatMessage(role="assistant", content="Earlier answer."),
            ChatMessage(role="system", content="Extra rule."),
            ChatMessage(role="user", content=""),
            ChatMessage(role="user", content="Follow-up?"),
        ],
        cache_hints=[CacheHint(target="message", message_index=0, ttl_seconds=3600)],
    )

    payload = _payload(request)

    assert payload.config["system_instruction"] == "Base rules.\n\nExtra rule."
    assert payload.contents == [
        {"role": "user", "parts": [{"text": "Part one."}, {"text": "Two."}]},
        {"role": "model", "parts": [{"text": "Earlier answer."}]},
        {"role": "user", "parts": [{"text": "Follow-up?"}]},
    ]
    # Cache hints are ignored: Gemini caches prefixes implicitly.
    assert "cache" not in json.dumps(payload.kwargs)


def test_tools_tool_choice_and_function_turns_are_mapped() -> None:
    request = ChatCompletionRequest(
        prompt="",
        json_mode=False,
        system_message="",
        messages=[
            ChatMessage(role="user", content="Find the retention policy."),
            ChatMessage(
                role="assistant",
                tool_calls=(
                    ProviderToolCall(
                        id=f"{SYNTHETIC_CALL_ID_PREFIX}0",
                        name="search_documents",
                        arguments='{"query": "retention"}',
                    ),
                    ProviderToolCall(id="fc_live_7", name="get_policy", arguments="not json"),
                    ProviderToolCall(id="fc_list", name="get_policy", arguments="[1]"),
                ),
            ),
            ChatMessage(
                role="tool",
                tool_call_id=f"{SYNTHETIC_CALL_ID_PREFIX}0",
                content='{"hits": ["c1"]}',
            ),
            ChatMessage(role="tool", tool_call_id="fc_live_7", content="plain result"),
            ChatMessage(role="user", content="Summarise."),
            ChatMessage(role="tool", tool_call_id="fc_list", content="[1, 2]"),
        ],
        tools=[_SEARCH, _POLICY],
        tool_choice="required",
    )

    payload = _payload(request)

    assert payload.config["tools"] == [
        {
            "function_declarations": [
                {
                    "name": "search_documents",
                    "description": "Search the corpus.",
                    "parameters_json_schema": dict(_SEARCH.parameters),
                },
                {
                    "name": "get_policy",
                    "description": "",
                    "parameters_json_schema": {"type": "object", "properties": {}},
                },
            ]
        }
    ]
    assert payload.config["tool_config"] == {"function_calling_config": {"mode": "ANY"}}
    # Native tools turn plain JSON mode off.
    assert "response_mime_type" not in payload.config
    assert payload.contents[1] == {
        "role": "model",
        "parts": [
            {"function_call": {"name": "search_documents", "args": {"query": "retention"}}},
            {"function_call": {"name": "get_policy", "args": {}, "id": "fc_live_7"}},
            {"function_call": {"name": "get_policy", "args": {}, "id": "fc_list"}},
        ],
    }
    # Parallel results share one user turn; synthetic ids are never sent back.
    assert payload.contents[2] == {
        "role": "user",
        "parts": [
            {"function_response": {"name": "search_documents", "response": {"hits": ["c1"]}}},
            {
                "function_response": {
                    "name": "get_policy",
                    "response": {"result": "plain result"},
                    "id": "fc_live_7",
                }
            },
        ],
    }
    assert payload.contents[3] == {"role": "user", "parts": [{"text": "Summarise."}]}
    assert payload.contents[4]["parts"][0]["function_response"]["response"] == {"result": "[1, 2]"}


@pytest.mark.parametrize(
    ("tool_choice", "expected"),
    [
        ("auto", {"mode": "AUTO"}),
        ("none", {"mode": "NONE"}),
        ("get_policy", {"mode": "ANY", "allowed_function_names": ["get_policy"]}),
    ],
)
def test_tool_choice_modes(tool_choice: str, expected: dict[str, Any]) -> None:
    request = ChatCompletionRequest(
        prompt="Q", json_mode=False, tools=[_SEARCH, _POLICY], tool_choice=tool_choice
    )

    assert _payload(request).config["tool_config"] == {"function_calling_config": expected}


def test_tool_result_for_unknown_call_is_rejected() -> None:
    request = ChatCompletionRequest(
        prompt="",
        json_mode=False,
        messages=[
            ChatMessage(role="user", content="Q"),
            ChatMessage(role="tool", tool_call_id="missing", content="secret tool output"),
        ],
        tools=[_SEARCH],
    )

    with pytest.raises(InvalidChatRequestError) as caught:
        _payload(request)
    assert "secret tool output" not in str(caught.value)


def test_streamed_request_flattens_tool_turns_and_sends_no_tools() -> None:
    request = ChatCompletionRequest(
        prompt="",
        json_mode=False,
        messages=[
            ChatMessage(role="user", content="Q"),
            ChatMessage(
                role="assistant",
                content="Calling.",
                tool_calls=(ProviderToolCall(id="c1", name="search_documents"),),
            ),
            ChatMessage(role="tool", tool_call_id="c1", content="result text"),
        ],
        tools=[_SEARCH],
        tool_choice="auto",
    )

    payload = _payload(request, streaming=True)

    assert "tools" not in payload.config
    assert "tool_config" not in payload.config
    assert payload.contents[1:] == [
        {"role": "model", "parts": [{"text": "Calling."}]},
        {"role": "user", "parts": [{"text": "result text"}]},
    ]


def test_response_schema_is_sent_as_json_schema() -> None:
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    request = ChatCompletionRequest(
        prompt="Q", json_mode=False, response_schema=ResponseSchema(name="answer", schema=schema)
    )

    payload = _payload(request)

    assert payload.config["response_mime_type"] == JSON_MIME_TYPE
    assert payload.config["response_json_schema"] == schema


def test_response_schema_with_native_tools_becomes_an_instruction() -> None:
    schema = {"type": "object", "required": ["answer"]}
    request = ChatCompletionRequest(
        prompt="Q",
        system_message="",
        tools=[_SEARCH],
        response_schema=ResponseSchema(name="answer", schema=schema),
    )

    payload = _payload(request)

    assert "response_mime_type" not in payload.config
    assert "response_json_schema" not in payload.config
    instruction = payload.config["system_instruction"]
    assert instruction.startswith(JSON_INSTRUCTION)
    assert json.dumps(schema, sort_keys=True) in instruction


def test_build_payload_revalidates_a_mutated_request() -> None:
    request = ChatCompletionRequest(prompt="Q")
    request.tool_choice = "undeclared"

    with pytest.raises(InvalidChatRequestError):
        _payload(request)


# --- results ----------------------------------------------------------------------------


async def test_complete_maps_text_usage_and_skips_thoughts() -> None:
    client = _Client(_recorded("text"))
    provider = GeminiChatProvider(client=client, model_name="gemini-unit")

    result = await provider.complete(ChatCompletionRequest(prompt="Q"))

    assert json.loads(result.content)["citations"] == ["c1"]
    assert "Weighing" not in result.content
    assert result.model == "gemini-contract-1"
    assert result.prompt_tokens == 120
    # Thinking tokens are billed as output.
    assert result.completion_tokens == 24
    assert result.total_tokens == 144
    assert result.cached_input_tokens == 0
    assert result.cache_write_tokens == 0
    assert result.stop_reason == StopReason.end_turn.value
    assert result.tool_calls == ()
    assert client.calls[0]["model"] == "gemini-unit"


async def test_complete_uses_the_request_model_and_cached_tokens() -> None:
    client = _Client(_recorded("cached"))
    provider = GeminiChatProvider(client=client, model_name="gemini-unit")

    result = await provider.complete(ChatCompletionRequest(prompt="Q", model="gemini-other"))

    assert client.calls[0]["model"] == "gemini-other"
    assert result.cached_prompt_tokens == 1536
    assert result.prompt_tokens == 2060
    assert result.completion_tokens == 64
    assert result.stop_reason == StopReason.max_tokens.value


async def test_complete_maps_function_calls_and_tool_use_stop() -> None:
    provider = GeminiChatProvider(client=_Client(_recorded("function_call")), model_name="m")

    result = await provider.complete(
        ChatCompletionRequest(prompt="Q", json_mode=False, tools=[_SEARCH, _POLICY])
    )

    assert result.content == "Looking that up."
    assert result.stop_reason == StopReason.tool_use.value
    assert result.tool_calls == (
        ProviderToolCall(
            id=f"{SYNTHETIC_CALL_ID_PREFIX}0",
            name="search_documents",
            arguments='{"query": "retention"}',
        ),
        ProviderToolCall(id="fc_live_7", name="get_policy", arguments='{"id": "p1"}'),
    )


@pytest.mark.parametrize("fixture", ["blocked", "safety"])
async def test_blocked_prompt_and_safety_finish_raise_content_filter(fixture: str) -> None:
    provider = GeminiChatProvider(client=_Client(_recorded(fixture)), model_name="m")

    with pytest.raises(ProviderContentFilterError, match="Gemini"):
        await provider.complete(ChatCompletionRequest(prompt="Q"))


async def test_response_without_candidates_or_usage_is_empty() -> None:
    provider = GeminiChatProvider(client=_Client(SimpleNamespace()), model_name="gemini-unit")

    result = await provider.complete(ChatCompletionRequest(prompt="Q"))

    assert result.content == ""
    assert result.model == "gemini-unit"
    assert (result.prompt_tokens, result.completion_tokens) == (0, 0)
    assert result.stop_reason is None


def test_parse_response_skips_nameless_function_calls() -> None:
    part = SimpleNamespace(text=None, thought=None, function_call=SimpleNamespace(name=""))
    response = SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]), finish_reason=None)]
    )

    assert parse_response(response).tool_calls == ()


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("STOP", "end_turn"),
        ("MAX_TOKENS", "max_tokens"),
        ("RECITATION", "content_filter"),
        ("MALFORMED_FUNCTION_CALL", "other"),
        ("FINISH_REASON_UNSPECIFIED", None),
        ("", None),
        (None, None),
        (types.FinishReason.SAFETY, "content_filter"),
    ],
)
def test_normalize_stop_reason(reason: object, expected: str | None) -> None:
    assert normalize_stop_reason(reason) == expected


def test_usage_counts_handles_missing_and_odd_values() -> None:
    assert usage_counts(None).prompt_tokens is None
    odd = usage_counts(
        SimpleNamespace(prompt_token_count=True, candidates_token_count=-3, thoughts_token_count=0)
    )
    assert odd.prompt_tokens is None
    assert odd.completion_tokens == 0
    thoughts_only = usage_counts(SimpleNamespace(thoughts_token_count=5))
    assert thoughts_only.completion_tokens == 5


def test_gemini_capabilities_are_registered() -> None:
    capabilities = default_capability_registry.provider_capabilities("gemini")

    assert capabilities.native_tools is True
    assert capabilities.prompt_caching is True
    assert capabilities.json_schema_output is True
    assert capabilities.supports_embeddings is True


# --- streaming --------------------------------------------------------------------------


async def test_stream_maps_text_usage_and_finish_and_closes() -> None:
    stream = _FakeStream(_recorded_stream())
    client = _Client(stream)
    provider = GeminiChatProvider(client=client, model_name="gemini-unit")

    chunks = [chunk async for chunk in provider.stream(ChatCompletionRequest(prompt="Q"))]

    assert "".join(chunk.text_delta for chunk in chunks) == "The retention period is 30 days."
    assert "Planning" not in "".join(chunk.text_delta for chunk in chunks)
    assert len(chunks) == 3
    first, _, last = chunks
    assert first.prompt_tokens == 120
    # Usage repeats on non-final chunks; cached tokens are reported on the final one only.
    assert first.cached_prompt_tokens is None
    assert last.cached_prompt_tokens == 100
    assert first.completion_tokens is None
    assert first.model == "gemini-contract-1"
    assert last.completion_tokens == 12
    assert last.finish_reason == StopReason.end_turn.value
    assert chunks[1].cached_prompt_tokens is None
    assert stream.closed is True
    assert "tools" not in client.calls[0]["config"]


async def test_stream_raises_content_filter_on_safety_chunk() -> None:
    stream = _FakeStream([_recorded("safety")])
    provider = GeminiChatProvider(client=_Client(stream), model_name="m")

    with pytest.raises(ProviderContentFilterError):
        async for _ in provider.stream(ChatCompletionRequest(prompt="Q")):
            pass  # pragma: no cover - the first chunk raises
    assert stream.closed is True


def _cached_metric(provider: str, model: str) -> float:
    for metric in LLM_CACHED_PROMPT_TOKENS_TOTAL.collect():
        for sample in metric.samples:
            if sample.name.endswith("_total") and sample.labels == {
                "provider": provider,
                "model": model,
            }:
                return float(sample.value)
    return 0.0


async def test_stream_through_resilience_counts_cached_tokens_once() -> None:
    model = "gemini-cached-metric"
    provider = GeminiChatProvider(client=_Client(_FakeStream(_recorded_stream())), model_name=model)
    wrapped = ResilientChatProvider(provider, "gemini")
    before = _cached_metric("gemini", model)

    chunks = [chunk async for chunk in wrapped.stream(ChatCompletionRequest(prompt="Q"))]

    assert len(chunks) == 3
    assert _cached_metric("gemini", model) - before == 100


def test_parse_stream_chunk_skips_empty_chunks() -> None:
    assert parse_stream_chunk(SimpleNamespace()) is None
