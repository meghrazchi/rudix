"""Anthropic Messages API mapping of ``ChatCompletionRequest`` and of the result (R11-05).

Request mapping:

- System text (``system_message`` and any ``system`` messages) goes to the top-level
  ``system`` field as text blocks; the other messages keep their order.
- ``tool`` messages become ``tool_result`` blocks in a user turn (consecutive results share
  one turn); assistant ``tool_calls`` become ``tool_use`` blocks.
- ``cache_hints`` become ``cache_control`` on the system, tool, or message block they name
  (at most four, the API limit; ``ttl_seconds`` above five minutes asks for the 1h cache).
- JSON output: a ``response_schema`` is sent as ``output_config.format``. Plain JSON mode
  uses a tool-forced schema when forced tool choice is enabled, otherwise an instruction in
  the system text (current models reject forced tool choice). Native tools turn plain JSON
  mode off, as for OpenAI.
- Streamed requests send no native tools (tool-call deltas are not surfaced on the stream);
  tool turns are flattened to text, as in the OpenAI adapters.
- ``temperature`` is sent only when sampling parameters are enabled.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.domains.ai.providers.errors import ProviderContentFilterError
from app.domains.ai.providers.protocols import (
    CacheHint,
    ChatCompletionRequest,
    ChatMessage,
    ProviderToolCall,
    StopReason,
)

# The API accepts at most four cache_control breakpoints per request.
MAX_CACHE_BREAKPOINTS = 4
JSON_TOOL_NAME = "json_response"
JSON_INSTRUCTION = "Respond with a single JSON object and nothing else."
_ONE_HOUR_TTL_AFTER_SECONDS = 300

_STOP_REASONS: dict[str, StopReason] = {
    "end_turn": StopReason.end_turn,
    "stop_sequence": StopReason.end_turn,
    "max_tokens": StopReason.max_tokens,
    "model_context_window_exceeded": StopReason.max_tokens,
    "tool_use": StopReason.tool_use,
    "refusal": StopReason.content_filter,
}

Block = dict[str, Any]
WireMessage = dict[str, Any]


@dataclass(frozen=True)
class WireOptions:
    """Adapter settings that shape the payload."""

    max_output_tokens: int
    send_sampling_params: bool = False
    forced_tool_choice: bool = False
    streaming: bool = False


@dataclass(frozen=True)
class WirePayload:
    """``messages.create`` arguments, and whether the answer arrives as the JSON tool call."""

    kwargs: dict[str, Any]
    json_tool: bool = False


def _text_blocks(message: ChatMessage) -> list[Block]:
    if isinstance(message.content, str):
        texts = [message.content]
    else:
        texts = [part.text for part in message.content]
    return [{"type": "text", "text": text} for text in texts if text]


def _tool_use_block(call: ProviderToolCall) -> Block:
    try:
        parsed = json.loads(call.arguments or "{}")
    except ValueError:
        parsed = {}
    return {
        "type": "tool_use",
        "id": call.id,
        "name": call.name,
        "input": parsed if isinstance(parsed, dict) else {},
    }


class _Conversation:
    """System blocks and wire messages, with where each request message ended up."""

    def __init__(self, native_tools: bool) -> None:
        self.native_tools = native_tools
        self.system: list[Block] = []
        self.messages: list[WireMessage] = []
        # request.messages index -> the block a cache hint on it attaches to
        self.anchors: dict[int, Block] = {}

    def add_system(self, text: str, index: int | None = None) -> None:
        if not text:
            return
        block: Block = {"type": "text", "text": text}
        self.system.append(block)
        if index is not None:
            self.anchors[index] = block

    def add(self, message: ChatMessage, index: int | None = None) -> None:
        if message.role == "system":
            self.add_system(message.text, index)
            return
        if message.role == "tool":
            self._add_tool_result(message, index)
            return
        blocks = _text_blocks(message)
        if message.role == "assistant" and self.native_tools:
            blocks.extend(_tool_use_block(call) for call in message.tool_calls)
        self._append(message.role, blocks, index)

    def _add_tool_result(self, message: ChatMessage, index: int | None) -> None:
        if not self.native_tools:
            self._append("user", _text_blocks(message), index)
            return
        block: Block = {
            "type": "tool_result",
            "tool_use_id": message.tool_call_id,
            "content": message.text,
        }
        last = self.messages[-1] if self.messages else None
        if (
            last is not None
            and last["role"] == "user"
            and last["content"][-1]["type"] == ("tool_result")
        ):
            # Results of parallel tool calls go back in one user turn.
            last["content"].append(block)
        else:
            self.messages.append({"role": "user", "content": [block]})
        if index is not None:
            self.anchors[index] = block

    def _append(self, role: str, blocks: list[Block], index: int | None) -> None:
        if not blocks:
            return
        self.messages.append({"role": role, "content": blocks})
        if index is not None:
            self.anchors[index] = blocks[-1]


def _conversation(request: ChatCompletionRequest, native_tools: bool) -> _Conversation:
    conversation = _Conversation(native_tools)
    if not request.messages:
        conversation.add_system(request.system_message)
        conversation.add(ChatMessage(role="user", content=request.prompt))
        return conversation
    if request.system_message and request.messages[0].role != "system":
        conversation.add_system(request.system_message)
    for index, message in enumerate(request.messages):
        conversation.add(message, index)
    return conversation


def _cache_control(hint: CacheHint) -> dict[str, str]:
    control = {"type": "ephemeral"}
    if hint.ttl_seconds is not None:
        control["ttl"] = "1h" if hint.ttl_seconds > _ONE_HOUR_TTL_AFTER_SECONDS else "5m"
    return control


def _apply_cache_hints(
    request: ChatCompletionRequest, conversation: _Conversation, tools: list[Block]
) -> None:
    applied = 0
    for hint in request.cache_hints:
        if applied >= MAX_CACHE_BREAKPOINTS:
            return
        target: Block | None
        if hint.target == "system":
            target = conversation.system[-1] if conversation.system else None
        elif hint.target == "tools":
            target = tools[-1] if tools else None
        else:
            target = conversation.anchors.get(hint.message_index or 0)
        if target is None:
            continue
        target["cache_control"] = _cache_control(hint)
        applied += 1
    _order_cache_ttls(conversation, tools)


def _order_cache_ttls(conversation: _Conversation, tools: list[Block]) -> None:
    """The API needs every 1h breakpoint before any 5m one in prompt order (tools, system,
    messages); a 1h breakpoint after a 5m (or default) one is downgraded to 5m."""
    blocks = [
        *tools,
        *conversation.system,
        *(block for message in conversation.messages for block in message["content"]),
    ]
    short_seen = False
    for block in blocks:
        control = block.get("cache_control")
        if control is None:
            continue
        if control.get("ttl") != "1h":
            short_seen = True
        elif short_seen:
            control["ttl"] = "5m"


def _tool_choice(tool_choice: str, forced: bool) -> dict[str, str]:
    if tool_choice in {"auto", "none"}:
        return {"type": tool_choice}
    if not forced:
        return {"type": "auto"}
    if tool_choice == "required":
        return {"type": "any"}
    return {"type": "tool", "name": tool_choice}


def build_payload(
    request: ChatCompletionRequest, *, model: str, options: WireOptions
) -> WirePayload:
    """The ``messages.create`` arguments for ``request``."""
    request.validate()
    native_tools = bool(request.tools) and not options.streaming
    conversation = _conversation(request, native_tools)
    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": request.max_tokens or options.max_output_tokens,
    }
    tools: list[Block] = []
    if native_tools:
        tools = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": dict(tool.parameters),
            }
            for tool in request.tools
        ]
        if request.tool_choice is not None:
            kwargs["tool_choice"] = _tool_choice(request.tool_choice, options.forced_tool_choice)
    json_tool = False
    if request.response_schema is not None:
        kwargs["output_config"] = {
            "format": {"type": "json_schema", "schema": dict(request.response_schema.schema)}
        }
    elif request.json_mode and not native_tools:
        if options.forced_tool_choice and not options.streaming:
            json_tool = True
            tools = [
                {
                    "name": JSON_TOOL_NAME,
                    "description": "Return the answer as one JSON object.",
                    "input_schema": {"type": "object"},
                }
            ]
            kwargs["tool_choice"] = {"type": "tool", "name": JSON_TOOL_NAME}
        else:
            conversation.add_system(JSON_INSTRUCTION)
    _apply_cache_hints(request, conversation, tools)
    kwargs["messages"] = conversation.messages
    if conversation.system:
        kwargs["system"] = conversation.system
    if tools:
        kwargs["tools"] = tools
    if options.send_sampling_params:
        kwargs["temperature"] = request.temperature
    return WirePayload(kwargs=kwargs, json_tool=json_tool)


def normalize_stop_reason(stop_reason: object) -> str | None:
    """An Anthropic ``stop_reason`` as a ``StopReason`` value; ``None`` when not reported."""
    if not isinstance(stop_reason, str) or not stop_reason:
        return None
    return _STOP_REASONS.get(stop_reason, StopReason.other).value


def raise_on_refusal(stop_reason: object) -> None:
    """A safety refusal carries no usable answer: raise the content-filter error."""
    if stop_reason == "refusal":
        raise ProviderContentFilterError("Anthropic declined to answer (refusal)")


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return max(0, value)


@dataclass(frozen=True)
class UsageCounts:
    """Usage in the provider-neutral sense: ``prompt_tokens`` includes cached reads and
    cache writes (Anthropic's ``input_tokens`` counts neither), as OpenAI's does."""

    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int
    cache_write_tokens: int


def usage_counts(usage: Any) -> UsageCounts:
    """Map an Anthropic ``usage`` object; missing counts are ``None`` (or 0 for cache)."""
    if usage is None:
        return UsageCounts(None, None, 0, 0)
    read = _int(getattr(usage, "cache_read_input_tokens", None)) or 0
    write = _int(getattr(usage, "cache_creation_input_tokens", None)) or 0
    input_tokens = _int(getattr(usage, "input_tokens", None))
    return UsageCounts(
        prompt_tokens=None if input_tokens is None else input_tokens + read + write,
        completion_tokens=_int(getattr(usage, "output_tokens", None)),
        cached_tokens=read,
        cache_write_tokens=write,
    )


@dataclass(frozen=True)
class ParsedMessage:
    content: str
    tool_calls: tuple[ProviderToolCall, ...]
    stop_reason: str | None


def parse_message(message: Any, *, json_tool: bool) -> ParsedMessage:
    """Text, tool calls, and stop reason of a Messages API response. Thinking and other
    non-text blocks are skipped; the JSON tool's input becomes the content."""
    texts: list[str] = []
    calls: list[ProviderToolCall] = []
    json_content: str | None = None
    for block in getattr(message, "content", None) or []:
        kind = getattr(block, "type", None)
        if kind == "text":
            text = getattr(block, "text", "")
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())
        elif kind == "tool_use":
            name = getattr(block, "name", None)
            if not isinstance(name, str) or not name:
                continue
            arguments = json.dumps(getattr(block, "input", None) or {})
            if json_tool and name == JSON_TOOL_NAME:
                json_content = arguments
                continue
            calls.append(
                ProviderToolCall(
                    id=str(getattr(block, "id", "") or ""), name=name, arguments=arguments
                )
            )
    stop_reason = normalize_stop_reason(getattr(message, "stop_reason", None))
    if json_content is not None:
        return ParsedMessage(json_content, tuple(calls), StopReason.end_turn.value)
    return ParsedMessage("\n".join(texts).strip(), tuple(calls), stop_reason)
