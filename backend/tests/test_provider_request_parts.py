"""Request parts, wire mapping, and provider capabilities of the R11-04 protocol extension."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.domains.ai.providers import default_capability_registry
from app.domains.ai.providers.capability_registry import ModelCapabilityRegistry
from app.domains.ai.providers.openai.streaming import build_chat_payload
from app.domains.ai.providers.openai.wire import (
    LOCAL_FEATURES,
    OPENAI_FEATURES,
    apply_tools,
    normalize_stop_reason,
    parse_tool_calls,
    response_format,
    wire_messages,
)
from app.domains.ai.providers.protocols import (
    CacheHint,
    ChatCompletionRequest,
    ChatCompletionResponse,
    ChatMessage,
    ContentPart,
    InvalidChatRequestError,
    ProviderToolCall,
    ProviderToolSpec,
    ResponseSchema,
    StopReason,
)
from app.domains.ai.providers.schemas import ProviderCapabilities

_TOOL = ProviderToolSpec(name="search_documents")
_PRIVATE = "confidential clause 7 text"


# ---------------------------------------------------------------------------
# Request defaults and effective messages
# ---------------------------------------------------------------------------


def test_default_request_keeps_legacy_shape() -> None:
    request = ChatCompletionRequest(prompt="Q", system_message="S")

    assert not request.uses_extended_fields
    assert request.wants_json
    assert [(m.role, m.text) for m in request.effective_messages()] == [
        ("system", "S"),
        ("user", "Q"),
    ]
    assert (request.messages, request.tools, request.cache_hints) == ([], [], [])
    assert request.tool_choice is None and request.response_schema is None


def test_messages_get_system_message_prepended() -> None:
    request = ChatCompletionRequest(prompt="", messages=[ChatMessage(role="user", content="Q")])

    assert request.uses_extended_fields
    assert [m.role for m in request.effective_messages()] == ["system", "user"]


def test_messages_starting_with_system_are_sent_as_given() -> None:
    messages = [ChatMessage(role="system", content="own"), ChatMessage(role="user", content="Q")]
    request = ChatCompletionRequest(prompt="", messages=messages)

    assert request.effective_messages() == messages


def test_empty_system_message_is_not_prepended_to_messages() -> None:
    request = ChatCompletionRequest(
        prompt="", system_message="", messages=[ChatMessage(role="user", content="Q")]
    )

    assert [m.role for m in request.effective_messages()] == ["user"]


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {"tools": [_TOOL]},
        {"cache_hints": [CacheHint()]},
        {"response_schema": ResponseSchema(name="answer", schema={"type": "object"})},
    ],
)
def test_any_extended_field_marks_the_request(request_kwargs: dict[str, object]) -> None:
    assert ChatCompletionRequest(prompt="Q", **request_kwargs).uses_extended_fields  # type: ignore[arg-type]


def test_response_schema_implies_json() -> None:
    request = ChatCompletionRequest(
        prompt="Q", json_mode=False, response_schema=ResponseSchema(name="a", schema={})
    )
    assert request.wants_json
    assert not ChatCompletionRequest(prompt="Q", json_mode=False).wants_json


def test_message_text_joins_content_parts() -> None:
    message = ChatMessage(role="user", content=(ContentPart(text="a"), ContentPart(text="b")))
    assert message.text == "a\n\nb"
    assert ChatMessage(role="user", content="plain").text == "plain"


def test_response_cached_input_tokens_aliases_cached_prompt_tokens() -> None:
    response = ChatCompletionResponse(
        content="",
        model="m",
        prompt_tokens=10,
        completion_tokens=1,
        total_tokens=11,
        latency_ms=1,
        cached_prompt_tokens=7,
    )
    assert response.cached_input_tokens == 7
    assert (response.tool_calls, response.stop_reason, response.cache_write_tokens) == (
        (),
        None,
        0,
    )


# ---------------------------------------------------------------------------
# Validation failures (safe messages: no content echoed)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("build", "fragment"),
    [
        (lambda: ChatMessage(role="robot", content=_PRIVATE), "role"),  # type: ignore[arg-type]
        (lambda: ChatMessage(role="tool", content=_PRIVATE), "tool_call_id"),
        (
            lambda: ChatMessage(
                role="user", content=_PRIVATE, tool_calls=(ProviderToolCall(id="1", name="x"),)
            ),
            "tool_calls",
        ),
        (lambda: ProviderToolSpec(name="bad name!"), "tool name"),
        (lambda: ProviderToolSpec(name=""), "tool name"),
        (lambda: ResponseSchema(name="no spaces", schema={}), "schema name"),
        (lambda: ChatCompletionRequest(prompt=_PRIVATE, tools=[_TOOL, _TOOL]), "unique"),
        (lambda: ChatCompletionRequest(prompt=_PRIVATE, tool_choice="required"), "required"),
        (
            lambda: ChatCompletionRequest(prompt=_PRIVATE, tools=[_TOOL], tool_choice="other"),
            "not declared",
        ),
        (
            lambda: ChatCompletionRequest(
                prompt=_PRIVATE,
                cache_hints=[CacheHint(target="everything")],  # type: ignore[arg-type]
            ),
            "target",
        ),
        (
            lambda: ChatCompletionRequest(prompt=_PRIVATE, cache_hints=[CacheHint(ttl_seconds=0)]),
            "ttl_seconds",
        ),
        (
            lambda: ChatCompletionRequest(prompt=_PRIVATE, cache_hints=[CacheHint(target="tools")]),
            "tools",
        ),
        (
            lambda: ChatCompletionRequest(
                prompt=_PRIVATE, cache_hints=[CacheHint(target="message")]
            ),
            "message_index",
        ),
        (
            lambda: ChatCompletionRequest(
                prompt="",
                messages=[ChatMessage(role="user", content=_PRIVATE)],
                cache_hints=[CacheHint(target="message", message_index=1)],
            ),
            "out of range",
        ),
        (
            lambda: ChatCompletionRequest(
                prompt=_PRIVATE, cache_hints=[CacheHint(target="system", message_index=0)]
            ),
            "messages only",
        ),
    ],
)
def test_inconsistent_parts_are_rejected_without_echoing_content(
    build: object, fragment: str
) -> None:
    with pytest.raises(InvalidChatRequestError) as caught:
        build()  # type: ignore[operator]

    assert fragment in str(caught.value)
    assert _PRIVATE not in str(caught.value)
    assert isinstance(caught.value, ValueError)


@pytest.mark.parametrize("choice", [None, "auto", "none"])
def test_tool_choice_modes_need_no_tools(choice: str | None) -> None:
    assert ChatCompletionRequest(prompt="Q", tool_choice=choice).tool_choice == choice


@pytest.mark.parametrize("choice", ["required", "search_documents"])
def test_tool_choice_with_declared_tools_is_accepted(choice: str) -> None:
    request = ChatCompletionRequest(prompt="Q", tools=[_TOOL], tool_choice=choice)
    assert request.tool_choice == choice


def test_valid_cache_hints_are_accepted() -> None:
    hints = [
        CacheHint(target="system", ttl_seconds=300),
        CacheHint(target="tools"),
        CacheHint(target="message", message_index=0),
    ]
    request = ChatCompletionRequest(
        prompt="",
        messages=[ChatMessage(role="user", content="Q")],
        tools=[_TOOL],
        cache_hints=hints,
    )
    assert request.cache_hints == hints


# ---------------------------------------------------------------------------
# OpenAI wire mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("finish_reason", "expected"),
    [
        ("stop", StopReason.end_turn),
        ("length", StopReason.max_tokens),
        ("tool_calls", StopReason.tool_use),
        ("function_call", StopReason.tool_use),
        ("content_filter", StopReason.content_filter),
        ("something_new", StopReason.other),
        ("", None),
        (None, None),
        (3, None),
    ],
)
def test_stop_reason_is_normalized(finish_reason: object, expected: str | None) -> None:
    assert normalize_stop_reason(finish_reason) == expected


def test_parse_tool_calls_skips_unusable_items() -> None:
    message = SimpleNamespace(
        tool_calls=[
            SimpleNamespace(id="a", function=SimpleNamespace(name="ok", arguments='{"x": 1}')),
            SimpleNamespace(id="b", function=None),
            SimpleNamespace(id="c", function=SimpleNamespace(name="", arguments="{}")),
            SimpleNamespace(id=None, function=SimpleNamespace(name="no_args", arguments=None)),
        ]
    )

    assert parse_tool_calls(message) == (
        ProviderToolCall(id="a", name="ok", arguments='{"x": 1}'),
        ProviderToolCall(id="", name="no_args", arguments="{}"),
    )


@pytest.mark.parametrize("message", [None, SimpleNamespace(tool_calls=None), object()])
def test_parse_tool_calls_without_a_list_is_empty(message: object) -> None:
    assert parse_tool_calls(message) == ()


@pytest.mark.parametrize("mode", ["auto", "none", "required"])
def test_tool_choice_modes_pass_through(mode: str) -> None:
    payload: dict[str, object] = {}
    apply_tools(
        payload, ChatCompletionRequest(prompt="Q", tools=[_TOOL], tool_choice=mode), OPENAI_FEATURES
    )
    assert payload["tool_choice"] == mode
    assert payload["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "search_documents",
                "description": "",
                "parameters": {"type": "object", "properties": {}},
            },
        }
    ]


def test_tools_without_choice_send_no_tool_choice() -> None:
    payload: dict[str, object] = {}
    apply_tools(payload, ChatCompletionRequest(prompt="Q", tools=[_TOOL]), OPENAI_FEATURES)
    assert "tool_choice" not in payload and "tools" in payload


def test_tools_are_dropped_for_local_endpoints() -> None:
    payload: dict[str, object] = {}
    apply_tools(
        payload,
        ChatCompletionRequest(prompt="Q", tools=[_TOOL], tool_choice="required"),
        LOCAL_FEATURES,
    )
    assert payload == {}


def test_response_format_without_json_or_schema_is_none() -> None:
    request = ChatCompletionRequest(prompt="Q", json_mode=False)
    assert response_format(request, json_mode=False, features=OPENAI_FEATURES) is None


def test_local_messages_flatten_parts_and_tool_turns() -> None:
    request = ChatCompletionRequest(
        prompt="",
        system_message="",
        messages=[
            ChatMessage(
                role="assistant",
                content="looking",
                tool_calls=(ProviderToolCall(id="1", name="search_documents"),),
            ),
            ChatMessage(role="tool", tool_call_id="1", content=(ContentPart(text="r"),)),
        ],
    )

    assert wire_messages(request, LOCAL_FEATURES) == [
        {"role": "assistant", "content": "looking"},
        {"role": "user", "content": "r"},
    ]


# ---------------------------------------------------------------------------
# Provider capabilities
# ---------------------------------------------------------------------------


def test_registered_provider_capabilities() -> None:
    openai_caps = default_capability_registry.provider_capabilities("openai")
    assert openai_caps.native_tools and openai_caps.prompt_caching
    assert openai_caps.json_schema_output and openai_caps.supports_embeddings
    assert openai_caps.max_context_tokens is None

    local_caps = default_capability_registry.provider_capabilities(" Local ")
    assert local_caps == ProviderCapabilities(provider="local", supports_embeddings=True)


def test_unknown_provider_gets_conservative_capabilities() -> None:
    registry = ModelCapabilityRegistry()

    caps = registry.provider_capabilities("Future")

    assert caps == ProviderCapabilities(provider="future")
    assert not (caps.native_tools or caps.prompt_caching or caps.supports_embeddings)
    assert caps.max_context_tokens is None


def test_register_provider_replaces_capabilities() -> None:
    registry = ModelCapabilityRegistry()
    registry.register_provider(ProviderCapabilities(provider="x", native_tools=True))
    registry.register_provider(ProviderCapabilities(provider="x", prompt_caching=True))

    caps = registry.provider_capabilities("x")
    assert caps.prompt_caching and not caps.native_tools


def test_register_provider_normalizes_key() -> None:
    registry = ModelCapabilityRegistry()
    registry.register_provider(ProviderCapabilities(provider=" OpenAI ", native_tools=True))

    assert registry.provider_capabilities("openai").native_tools


# ---------------------------------------------------------------------------
# Review follow-ups: prompt with messages, re-validation, hashing
# ---------------------------------------------------------------------------


def test_prompt_with_messages_is_rejected() -> None:
    with pytest.raises(InvalidChatRequestError, match="prompt must be empty"):
        ChatCompletionRequest(prompt=_PRIVATE, messages=[ChatMessage(role="user", content="Q")])


def test_request_changed_after_construction_is_revalidated_before_sending() -> None:
    request = ChatCompletionRequest(prompt="", tools=[_TOOL])
    request.tool_choice = "undeclared_tool"

    with pytest.raises(InvalidChatRequestError, match="not declared"):
        build_chat_payload(request, model="m", json_mode=False)


def test_tool_spec_and_response_schema_are_hashable_by_name() -> None:
    schema = ResponseSchema(name="answer", schema={"type": "object"})
    same = ResponseSchema(name="answer", schema={"type": "object"})

    assert len({_TOOL, ProviderToolSpec(name="search_documents")}) == 1
    assert hash(schema) == hash(same) and len({schema, same}) == 1


# ---------------------------------------------------------------------------
# Tools versus JSON object mode, and tools on streamed requests
# ---------------------------------------------------------------------------


def test_tools_with_default_json_mode_send_no_json_object_format() -> None:
    request = ChatCompletionRequest(prompt="Q", tools=[_TOOL], tool_choice="auto")
    assert request.json_mode is True
    payload = build_chat_payload(request, model="m", json_mode=request.json_mode)
    assert "tools" in payload and payload["tool_choice"] == "auto"
    assert "response_format" not in payload


def test_tools_with_response_schema_keep_the_schema_format() -> None:
    schema = ResponseSchema(name="answer", schema={"type": "object"})
    request = ChatCompletionRequest(prompt="Q", tools=[_TOOL], response_schema=schema)
    payload = build_chat_payload(request, model="m", json_mode=request.json_mode)
    fmt = payload["response_format"]
    assert isinstance(fmt, dict) and fmt["type"] == "json_schema"


def test_local_tools_keep_json_object_mode() -> None:
    request = ChatCompletionRequest(prompt="Q", tools=[_TOOL])
    fmt = response_format(request, json_mode=True, features=LOCAL_FEATURES)
    assert fmt == {"type": "json_object"}


def test_streamed_request_sends_no_native_tools() -> None:
    request = ChatCompletionRequest(
        prompt="",
        messages=[
            ChatMessage(role="user", content="Q"),
            ChatMessage(
                role="assistant",
                content="",
                tool_calls=(ProviderToolCall(id="c1", name="search_documents", arguments="{}"),),
            ),
            ChatMessage(role="tool", content="result", tool_call_id="c1"),
        ],
        tools=[_TOOL],
        tool_choice="required",
    )
    payload = build_chat_payload(request, model="m", json_mode=True, streaming=True)
    assert "tools" not in payload and "tool_choice" not in payload
    assert payload["response_format"] == {"type": "json_object"}
    messages = payload["messages"]
    assert isinstance(messages, list)
    assert all("tool_calls" not in m and m["role"] != "tool" for m in messages)


def test_max_tokens_is_sent_when_set() -> None:
    request = ChatCompletionRequest(prompt="Q", max_tokens=64)
    payload = build_chat_payload(request, model="m", json_mode=False, streaming=True)
    assert payload["max_tokens"] == 64
