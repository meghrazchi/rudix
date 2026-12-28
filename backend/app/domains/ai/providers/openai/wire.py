"""OpenAI chat-completions wire mapping of the R11-04 request and result parts.

``WireFeatures`` says which optional parts an adapter sends natively; everything else is
dropped or flattened so a request built for any provider still works (callers never branch on
the provider). The legacy request shape (no R11-04 field set) is mapped exactly as before.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urlsplit

from app.domains.ai.providers.protocols import (
    ChatCompletionRequest,
    ChatMessage,
    ProviderToolCall,
    StopReason,
)

_STOP_REASONS: dict[str, StopReason] = {
    "stop": StopReason.end_turn,
    "length": StopReason.max_tokens,
    "tool_calls": StopReason.tool_use,
    "function_call": StopReason.tool_use,
    "content_filter": StopReason.content_filter,
}


@dataclass(frozen=True)
class WireFeatures:
    """Optional parts an OpenAI-wire endpoint accepts natively."""

    native_tools: bool = True
    json_schema_output: bool = True
    content_parts: bool = True
    # R12-04: ``prompt_cache_key`` routes repeated prefixes to the same OpenAI cache.
    prompt_cache_key: bool = True
    # R18-03: ``seed`` makes an evaluation answer reproducible where the endpoint honours it.
    seed: bool = True


OPENAI_FEATURES = WireFeatures()
# Local OpenAI-compatible servers differ widely: send plain text, JSON object mode only.
LOCAL_FEATURES = WireFeatures(
    native_tools=False,
    json_schema_output=False,
    content_parts=False,
    prompt_cache_key=False,
    seed=False,
)

# The platform OpenAI API host; only it is known to accept ``prompt_cache_key``.
OPENAI_PLATFORM_HOST = "api.openai.com"


def openai_features_for(base_url: str | None) -> WireFeatures:
    """Wire features for an OpenAI adapter on ``base_url`` (``None`` is the platform API).

    An organization key with an allowlisted custom ``base_url`` (R11-09, e.g. a proxy or an
    Azure-style gateway) may reject unknown parameters, so ``prompt_cache_key`` is sent only
    to the platform host (R12-04)."""
    if base_url is None or urlsplit(base_url).hostname == OPENAI_PLATFORM_HOST:
        return OPENAI_FEATURES
    return replace(OPENAI_FEATURES, prompt_cache_key=False, seed=False)


def _content(message: ChatMessage, features: WireFeatures) -> object:
    if isinstance(message.content, str):
        return message.content
    if not features.content_parts:
        return message.text
    return [{"type": "text", "text": part.text} for part in message.content]


def _message(message: ChatMessage, features: WireFeatures) -> dict[str, object]:
    if message.role == "tool" and not features.native_tools:
        # Without native tools a tool result is plain context for the next turn.
        return {"role": "user", "content": message.text}
    wire: dict[str, object] = {"role": message.role, "content": _content(message, features)}
    if message.role == "tool":
        wire["tool_call_id"] = message.tool_call_id
    if message.tool_calls and features.native_tools:
        wire["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in message.tool_calls
        ]
    return wire


def wire_messages(
    request: ChatCompletionRequest, features: WireFeatures
) -> list[dict[str, object]]:
    """The request's conversation in the OpenAI ``messages`` format."""
    if not request.messages:
        return [
            {"role": "system", "content": request.system_message},
            {"role": "user", "content": request.prompt},
        ]
    return [_message(message, features) for message in request.effective_messages()]


def _tool_choice(tool_choice: str) -> object:
    if tool_choice in {"auto", "none", "required"}:
        return tool_choice
    return {"type": "function", "function": {"name": tool_choice}}


def apply_tools(
    payload: dict[str, object], request: ChatCompletionRequest, features: WireFeatures
) -> None:
    """Add ``tools`` and ``tool_choice`` when the endpoint supports native tools."""
    if not request.tools or not features.native_tools:
        return
    payload["tools"] = [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": dict(tool.parameters),
            },
        }
        for tool in request.tools
    ]
    if request.tool_choice is not None:
        payload["tool_choice"] = _tool_choice(request.tool_choice)


def response_format(
    request: ChatCompletionRequest, *, json_mode: bool, features: WireFeatures
) -> dict[str, object] | None:
    """``response_format``: a strict JSON schema when supported, else JSON object mode.

    JSON object mode is left out when native tools are sent: it would force a JSON text reply
    (and needs "json" in the messages), so the model could not call a tool."""
    schema = request.response_schema
    if schema is not None and features.json_schema_output:
        return {
            "type": "json_schema",
            "json_schema": {
                "name": schema.name,
                "schema": dict(schema.schema),
                "strict": schema.strict,
            },
        }
    if json_mode and not (request.tools and features.native_tools):
        return {"type": "json_object"}
    return None


def parse_tool_calls(message: Any) -> tuple[ProviderToolCall, ...]:
    """Tool calls of a completion message; items without a function are skipped."""
    calls = getattr(message, "tool_calls", None)
    if not isinstance(calls, list | tuple):
        return ()
    parsed: list[ProviderToolCall] = []
    for call in calls:
        function = getattr(call, "function", None)
        name = getattr(function, "name", None) if function is not None else None
        if not isinstance(name, str) or not name:
            continue
        arguments = getattr(function, "arguments", None)
        parsed.append(
            ProviderToolCall(
                id=str(getattr(call, "id", "") or ""),
                name=name,
                arguments=arguments if isinstance(arguments, str) and arguments else "{}",
            )
        )
    return tuple(parsed)


def normalize_stop_reason(finish_reason: object) -> str | None:
    """An OpenAI ``finish_reason`` as a ``StopReason`` value; ``None`` when not reported."""
    if not isinstance(finish_reason, str) or not finish_reason:
        return None
    return _STOP_REASONS.get(finish_reason, StopReason.other).value
