"""AnthropicChatProvider (R11-05): request mapping, results, usage, tool calls, streaming.

Runs against recorded Messages API responses and stream events in
``tests/fixtures/provider_contract`` through a fake client: no network.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from anthropic.types import Message, RawMessageStreamEvent
from pydantic import TypeAdapter

from app.domains.ai.providers import default_capability_registry
from app.domains.ai.providers.anthropic.adapter import AnthropicChatProvider
from app.domains.ai.providers.anthropic.wire import (
    JSON_INSTRUCTION,
    JSON_TOOL_NAME,
    WireOptions,
    build_payload,
    normalize_stop_reason,
    parse_message,
    usage_counts,
)
from app.domains.ai.providers.errors import ProviderContentFilterError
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

_FIXTURES = Path(__file__).parent / "fixtures" / "provider_contract"
_EVENTS: TypeAdapter[Any] = TypeAdapter(RawMessageStreamEvent)  # type: ignore[arg-type]


def _recorded(name: str) -> Message:
    data = json.loads((_FIXTURES / f"anthropic_message_{name}.json").read_text("utf-8"))
    return Message.model_validate(data)


def _recorded_events() -> list[Any]:
    raw = json.loads((_FIXTURES / "anthropic_stream_text.json").read_text("utf-8"))
    return [_EVENTS.validate_python(item) for item in raw]


class _FakeStream:
    def __init__(self, events: list[Any], error: Exception | None = None) -> None:
        self._events = events
        self._error = error
        self.closed = False

    def __aiter__(self) -> AsyncIterator[Any]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Any]:
        for event in self._events:
            yield event
        if self._error is not None:
            raise self._error

    async def close(self) -> None:
        self.closed = True


class _Messages:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


class _Client:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.messages = _Messages(response, error)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.messages.calls


def _provider(client: _Client, **kwargs: Any) -> AnthropicChatProvider:
    return AnthropicChatProvider(
        client=client, model_name="claude-contract-1", max_output_tokens=2048, **kwargs
    )


_SEARCH = ProviderToolSpec(
    name="search_documents",
    description="Search the organization's documents.",
    parameters={"type": "object", "properties": {"query": {"type": "string"}}},
)
_SCHEMA = ResponseSchema(
    name="grounded_answer",
    schema={"type": "object", "properties": {"answer": {"type": "string"}}},
)


def _extended_request(**overrides: Any) -> ChatCompletionRequest:
    fields: dict[str, Any] = {
        "prompt": "",
        "model": "claude-request-model",
        "json_mode": False,
        "messages": [
            ChatMessage(
                role="user",
                content=(ContentPart(text="Context block"), ContentPart(text="Question?")),
            ),
            ChatMessage(
                role="assistant",
                tool_calls=(
                    ProviderToolCall(
                        id="toolu_1", name="search_documents", arguments='{"query": "x"}'
                    ),
                    ProviderToolCall(id="toolu_2", name="search_documents", arguments="[1]"),
                    ProviderToolCall(id="toolu_3", name="search_documents", arguments="{bad"),
                ),
            ),
            ChatMessage(role="tool", tool_call_id="toolu_1", content="three results"),
            ChatMessage(role="tool", tool_call_id="toolu_2", content="no results"),
        ],
        "tools": [_SEARCH],
        "tool_choice": "auto",
    }
    fields.update(overrides)
    return ChatCompletionRequest(**fields)


# --- request mapping -------------------------------------------------------------------


async def test_legacy_request_maps_system_prompt_and_json_instruction() -> None:
    client = _Client(_recorded("text"))
    await _provider(client).complete(
        ChatCompletionRequest(prompt="Q", system_message="S", temperature=0.3)
    )

    payload = client.calls[0]
    assert payload["model"] == "claude-contract-1"
    assert payload["max_tokens"] == 2048
    assert payload["system"] == [
        {"type": "text", "text": "S"},
        {"type": "text", "text": JSON_INSTRUCTION},
    ]
    assert payload["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Q"}]}]
    # Current models reject sampling parameters and forced tool choice.
    assert "temperature" not in payload
    assert "tools" not in payload and "tool_choice" not in payload
    assert "output_config" not in payload


async def test_sampling_params_and_max_tokens_follow_settings_and_request() -> None:
    client = _Client(_recorded("text"))
    await _provider(client, send_sampling_params=True).complete(
        ChatCompletionRequest(
            prompt="Q", system_message="", temperature=0.3, max_tokens=64, json_mode=False
        )
    )

    payload = client.calls[0]
    assert payload["temperature"] == 0.3
    assert payload["max_tokens"] == 64
    assert "system" not in payload


async def test_extended_request_maps_tools_turns_and_cache_hints() -> None:
    client = _Client(_recorded("text"))
    request = _extended_request(
        cache_hints=[
            CacheHint(target="system", ttl_seconds=3600),
            CacheHint(target="tools", ttl_seconds=7200),
            CacheHint(target="message", message_index=0, ttl_seconds=60),
            CacheHint(target="message", message_index=2),
        ]
    )
    await _provider(client).complete(request)

    payload = client.calls[0]
    assert payload["model"] == "claude-request-model"
    assert payload["system"] == [
        {
            "type": "text",
            "text": request.system_message,
            "cache_control": {"type": "ephemeral", "ttl": "1h"},
        }
    ]
    assert payload["tools"] == [
        {
            "name": "search_documents",
            "description": "Search the organization's documents.",
            "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}},
            "cache_control": {"type": "ephemeral", "ttl": "1h"},
        }
    ]
    assert payload["tool_choice"] == {"type": "auto"}
    user, assistant, results = payload["messages"]
    assert user["content"] == [
        {"type": "text", "text": "Context block"},
        {
            "type": "text",
            "text": "Question?",
            "cache_control": {"type": "ephemeral", "ttl": "5m"},
        },
    ]
    assert assistant == {
        "role": "assistant",
        "content": [
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": "search_documents",
                "input": {"query": "x"},
            },
            {"type": "tool_use", "id": "toolu_2", "name": "search_documents", "input": {}},
            {"type": "tool_use", "id": "toolu_3", "name": "search_documents", "input": {}},
        ],
    }
    # Results of parallel calls share one user turn.
    assert results["role"] == "user"
    assert results["content"] == [
        {
            "type": "tool_result",
            "tool_use_id": "toolu_1",
            "content": "three results",
            "cache_control": {"type": "ephemeral"},
        },
        {"type": "tool_result", "tool_use_id": "toolu_2", "content": "no results"},
    ]


async def test_cache_hints_are_capped_at_four_and_skip_missing_targets() -> None:
    hints = [CacheHint(target="message", message_index=i) for i in range(3)]
    request = ChatCompletionRequest(
        prompt="",
        system_message="",
        messages=[
            ChatMessage(role="user", content="one"),
            ChatMessage(role="assistant", content=""),
            ChatMessage(role="user", content="three"),
            ChatMessage(role="assistant", content="four"),
            ChatMessage(role="user", content="five"),
        ],
        cache_hints=[
            CacheHint(target="system"),
            *hints,
            CacheHint(target="message", message_index=3),
            CacheHint(target="message", message_index=4),
        ],
    )

    payload = build_payload(request, model="m", options=WireOptions(max_output_tokens=10))

    # JSON mode adds the instruction as the only system text.
    marked = [
        block
        for message in payload.kwargs["messages"]
        for block in message["content"]
        if "cache_control" in block
    ]
    system_marked = [b for b in payload.kwargs["system"] if "cache_control" in b]
    # system + messages 0, 2, 3 (message 1 is empty and dropped); message 4 is over the cap.
    assert len(system_marked) == 1
    assert [block["text"] for block in marked] == ["one", "three", "four"]
    assert [m["role"] for m in payload.kwargs["messages"]] == [
        "user",
        "user",
        "assistant",
        "user",
    ]


async def test_one_hour_breakpoint_after_a_shorter_one_is_downgraded() -> None:
    request = ChatCompletionRequest(
        prompt="",
        system_message="Rules",
        json_mode=False,
        messages=[
            ChatMessage(role="user", content="one"),
            ChatMessage(role="assistant", content="two"),
            ChatMessage(role="user", content="three"),
        ],
        # Hint order differs from prompt order: system (5m) comes before every message.
        cache_hints=[
            CacheHint(target="message", message_index=2, ttl_seconds=3600),
            CacheHint(target="message", message_index=0, ttl_seconds=3600),
            CacheHint(target="system", ttl_seconds=60),
        ],
    )

    payload = build_payload(request, model="m", options=WireOptions(max_output_tokens=10))

    assert payload.kwargs["system"][0]["cache_control"] == {"type": "ephemeral", "ttl": "5m"}
    controls = [m["content"][-1].get("cache_control") for m in payload.kwargs["messages"]]
    assert controls == [
        {"type": "ephemeral", "ttl": "5m"},
        None,
        {"type": "ephemeral", "ttl": "5m"},
    ]


async def test_one_hour_breakpoints_before_shorter_ones_are_kept() -> None:
    request = ChatCompletionRequest(
        prompt="",
        system_message="Rules",
        json_mode=False,
        messages=[ChatMessage(role="user", content="one")],
        cache_hints=[
            CacheHint(target="message", message_index=0),
            CacheHint(target="system", ttl_seconds=3600),
        ],
    )

    payload = build_payload(request, model="m", options=WireOptions(max_output_tokens=10))

    assert payload.kwargs["system"][0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert payload.kwargs["messages"][0]["content"][-1]["cache_control"] == {"type": "ephemeral"}


async def test_system_messages_in_conversation_go_to_top_level_system() -> None:
    request = ChatCompletionRequest(
        prompt="",
        system_message="ignored when the conversation starts with system",
        json_mode=False,
        messages=[
            ChatMessage(role="system", content="Rules"),
            ChatMessage(role="user", content="Q"),
            ChatMessage(role="system", content="Later rule"),
        ],
        cache_hints=[CacheHint(target="message", message_index=2)],
    )

    kwargs = build_payload(request, model="m", options=WireOptions(max_output_tokens=10)).kwargs

    assert kwargs["system"] == [
        {"type": "text", "text": "Rules"},
        {"type": "text", "text": "Later rule", "cache_control": {"type": "ephemeral"}},
    ]
    assert kwargs["messages"] == [{"role": "user", "content": [{"type": "text", "text": "Q"}]}]


async def test_response_schema_goes_to_output_config() -> None:
    client = _Client(_recorded("text"))
    await _provider(client).complete(ChatCompletionRequest(prompt="Q", response_schema=_SCHEMA))

    payload = client.calls[0]
    assert payload["output_config"] == {
        "format": {
            "type": "json_schema",
            "schema": {"type": "object", "properties": {"answer": {"type": "string"}}},
        }
    }
    assert all(block["text"] != JSON_INSTRUCTION for block in payload["system"])


async def test_tools_with_default_json_mode_do_not_force_json() -> None:
    client = _Client(_recorded("tool_use"))
    result = await _provider(client).complete(
        ChatCompletionRequest(prompt="Q", tools=[_SEARCH], tool_choice="required")
    )

    payload = client.calls[0]
    # Forced tool choice is off by default (current models reject it): required -> auto.
    assert payload["tool_choice"] == {"type": "auto"}
    assert all(block["text"] != JSON_INSTRUCTION for block in payload["system"])
    assert result.stop_reason == StopReason.tool_use


async def test_forced_tool_choice_maps_required_and_named_tools() -> None:
    options = WireOptions(max_output_tokens=10, forced_tool_choice=True)
    required = build_payload(
        ChatCompletionRequest(prompt="Q", tools=[_SEARCH], tool_choice="required"),
        model="m",
        options=options,
    )
    named = build_payload(
        ChatCompletionRequest(prompt="Q", tools=[_SEARCH], tool_choice="search_documents"),
        model="m",
        options=options,
    )
    none = build_payload(
        ChatCompletionRequest(prompt="Q", tools=[_SEARCH], tool_choice="none"),
        model="m",
        options=options,
    )

    assert required.kwargs["tool_choice"] == {"type": "any"}
    assert named.kwargs["tool_choice"] == {"type": "tool", "name": "search_documents"}
    assert none.kwargs["tool_choice"] == {"type": "none"}


async def test_json_mode_uses_tool_forced_schema_when_enabled() -> None:
    client = _Client(_recorded("json_tool"))
    result = await _provider(client, forced_tool_choice=True).complete(
        ChatCompletionRequest(prompt="Q", cache_hints=[CacheHint(target="system")])
    )

    payload = client.calls[0]
    assert payload["tool_choice"] == {"type": "tool", "name": JSON_TOOL_NAME}
    assert payload["tools"][0]["name"] == JSON_TOOL_NAME
    assert json.loads(result.content) == {"answer": "30 days", "not_found": False}
    assert result.tool_calls == ()
    assert result.stop_reason == StopReason.end_turn


async def test_invalid_request_is_rejected_before_sending() -> None:
    client = _Client(_recorded("text"))
    request = ChatCompletionRequest(prompt="Q")
    request.tool_choice = "missing_tool"

    with pytest.raises(InvalidChatRequestError):
        await _provider(client).complete(request)
    assert client.calls == []


# --- results and usage ----------------------------------------------------------------


async def test_text_result_skips_thinking_and_maps_usage() -> None:
    result = await _provider(_Client(_recorded("text"))).complete(ChatCompletionRequest(prompt="Q"))

    assert json.loads(result.content)["answer"] == "The retention period is 30 days."
    assert result.model == "claude-contract-1"
    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens) == (120, 18, 138)
    assert result.stop_reason == StopReason.end_turn
    assert result.tool_calls == ()
    assert result.cached_input_tokens == 0
    assert result.cache_write_tokens == 0


async def test_tool_calls_are_mapped() -> None:
    result = await _provider(_Client(_recorded("tool_use"))).complete(_extended_request())

    assert result.content == "Searching the documents."
    assert result.stop_reason == StopReason.tool_use
    assert result.tool_calls == (
        ProviderToolCall(
            id="toolu_contract_1", name="search_documents", arguments='{"query": "retention"}'
        ),
        ProviderToolCall(id="toolu_contract_2", name="get_document", arguments="{}"),
    )


async def test_cache_read_and_write_tokens_are_mapped() -> None:
    result = await _provider(_Client(_recorded("cached"))).complete(
        ChatCompletionRequest(prompt="Q", cache_hints=[CacheHint(target="system")])
    )

    # prompt_tokens counts uncached input, cache reads, and cache writes.
    assert result.prompt_tokens == 64 + 1536 + 512
    assert result.cached_input_tokens == result.cached_prompt_tokens == 1536
    assert result.cache_write_tokens == 512
    assert result.stop_reason == StopReason.max_tokens


async def test_refusal_raises_content_filter_error() -> None:
    with pytest.raises(ProviderContentFilterError):
        await _provider(_Client(_recorded("refusal"))).complete(ChatCompletionRequest(prompt="Q"))


async def test_message_without_usage_or_model_falls_back() -> None:
    bare = SimpleNamespace(
        content=[SimpleNamespace(type="tool_use", name="", input={})], stop_reason=None
    )

    result = await _provider(_Client(bare)).complete(ChatCompletionRequest(prompt="Q"))

    assert result.model == "claude-contract-1"
    assert (result.prompt_tokens, result.completion_tokens) == (0, 0)
    assert result.content == ""
    assert result.stop_reason is None


def test_stop_reasons_and_usage_helpers() -> None:
    assert normalize_stop_reason("stop_sequence") == StopReason.end_turn
    assert normalize_stop_reason("model_context_window_exceeded") == StopReason.max_tokens
    assert normalize_stop_reason("pause_turn") == StopReason.other
    assert normalize_stop_reason("") is None
    counts = usage_counts(type("U", (), {"input_tokens": True, "output_tokens": -5})())
    assert (counts.prompt_tokens, counts.completion_tokens) == (None, 0)
    assert usage_counts(None).prompt_tokens is None
    parsed = parse_message(type("M", (), {"content": None})(), json_tool=False)
    assert parsed.content == "" and parsed.stop_reason is None


# --- streaming ------------------------------------------------------------------------


async def test_stream_maps_text_deltas_usage_and_stop_reason() -> None:
    stream = _FakeStream(_recorded_events())
    client = _Client(stream)

    chunks = [chunk async for chunk in _provider(client).stream(_extended_request())]

    payload = client.calls[0]
    assert payload["stream"] is True
    # Tool-call deltas are not surfaced on the stream, so no tools are offered.
    assert "tools" not in payload and "tool_choice" not in payload
    assert [m["role"] for m in payload["messages"]] == ["user", "user", "user"]
    assert "".join(chunk.text_delta for chunk in chunks) == '{"answer": "30 days"}'
    start = chunks[0]
    assert (start.prompt_tokens, start.cached_prompt_tokens, start.cache_write_tokens) == (
        40 + 1024 + 256,
        1024,
        256,
    )
    assert start.model == "claude-contract-1"
    last = chunks[-1]
    assert last.completion_tokens == 15
    assert last.prompt_tokens is None
    assert last.finish_reason == StopReason.end_turn
    assert stream.closed is True


async def test_stream_json_mode_uses_instruction_even_with_forced_tool_choice() -> None:
    client = _Client(_FakeStream([]))
    provider = _provider(client, forced_tool_choice=True)

    assert [chunk async for chunk in provider.stream(ChatCompletionRequest(prompt="Q"))] == []

    payload = client.calls[0]
    assert "tools" not in payload
    assert payload["system"][-1]["text"] == JSON_INSTRUCTION


async def test_stream_message_delta_with_input_usage_and_refusal() -> None:
    usage_event = _EVENTS.validate_python(
        {
            "type": "message_delta",
            "delta": {"stop_reason": "max_tokens", "stop_sequence": None},
            "usage": {
                "input_tokens": 10,
                "output_tokens": 7,
                "cache_read_input_tokens": 3,
                "cache_creation_input_tokens": 2,
            },
        }
    )
    refusal = _EVENTS.validate_python(
        {
            "type": "message_delta",
            "delta": {"stop_reason": "refusal", "stop_sequence": None},
            "usage": {"output_tokens": 1},
        }
    )
    stream = _FakeStream([usage_event, refusal])

    chunks: list[Any] = []
    with pytest.raises(ProviderContentFilterError):
        async for chunk in _provider(_Client(stream)).stream(ChatCompletionRequest(prompt="Q")):
            chunks.append(chunk)

    assert (chunks[0].prompt_tokens, chunks[0].cached_prompt_tokens) == (15, 3)
    assert chunks[0].cache_write_tokens == 2
    assert chunks[0].finish_reason == StopReason.max_tokens
    assert stream.closed is True


async def test_stream_skips_empty_text_delta() -> None:
    empty = _EVENTS.validate_python(
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": ""}}
    )
    client = _Client(_FakeStream([empty]))

    chunks = [c async for c in _provider(client).stream(ChatCompletionRequest(prompt="Q"))]

    assert chunks == []


# --- capabilities ---------------------------------------------------------------------


def test_capabilities_come_from_settings_catalogue() -> None:
    caps = default_capability_registry.provider_capabilities("anthropic")
    assert caps.native_tools and caps.prompt_caching and caps.json_schema_output
    assert caps.supports_embeddings is False
    model = default_capability_registry.require("anthropic", "claude-opus-5-5")
    assert model.supports_tool_calling and model.is_chat_model
    assert not model.is_embedding_model
