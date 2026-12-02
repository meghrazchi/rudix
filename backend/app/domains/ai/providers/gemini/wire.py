"""Gemini ``generate_content`` mapping of ``ChatCompletionRequest`` and of the result (R11-06).

Request mapping:

- System text (``system_message`` and any ``system`` messages) becomes
  ``config.system_instruction``; the other messages keep their order with roles ``user`` and
  ``model``.
- Assistant ``tool_calls`` become ``function_call`` parts; ``tool`` messages become
  ``function_response`` parts in a user turn (consecutive results share one turn), named
  after the call they answer.
- ``tools`` become one ``function_declarations`` tool (JSON Schema parameters);
  ``tool_choice`` maps to the function-calling mode (``auto`` AUTO, ``none`` NONE,
  ``required`` ANY, a tool name ANY restricted to that function).
- JSON output: ``response_schema`` is sent as ``response_json_schema`` and ``json_mode`` as
  ``response_mime_type=application/json``. Native tools turn plain JSON mode off (as for
  OpenAI); a ``response_schema`` sent with native tools becomes an instruction, since
  Gemini 2.5 models reject JSON output together with function calling.
- ``cache_hints`` are ignored: Gemini caches repeated prompt prefixes implicitly and reports
  the cached tokens.
- Streamed requests send no native tools (function-call deltas are not surfaced on the
  stream); tool turns are flattened to text, as in the other adapters.
- ``temperature`` is sent only when sampling parameters are enabled; ``max_output_tokens``
  only when the request sets ``max_tokens``.

Result mapping: text parts (thought parts are skipped), function calls, the stop reason, and
usage with cached content tokens. A blocked prompt or a safety finish raises the
content-filter error.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.domains.ai.providers.errors import ProviderContentFilterError
from app.domains.ai.providers.protocols import (
    ChatCompletionRequest,
    ChatMessage,
    InvalidChatRequestError,
    ProviderToolCall,
    StopReason,
)

JSON_MIME_TYPE = "application/json"
JSON_INSTRUCTION = "Respond with a single JSON object and nothing else."
# Gemini often omits function call ids; the adapter then makes one with this prefix, and
# never sends such an id back to the API.
SYNTHETIC_CALL_ID_PREFIX = "gemini_call_"

# Finish reasons that withhold the answer for safety or policy reasons.
_FILTER_FINISH_REASONS = frozenset(
    {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
    }
)
_STOP_REASONS: dict[str, StopReason] = {
    "STOP": StopReason.end_turn,
    "MAX_TOKENS": StopReason.max_tokens,
    **{reason: StopReason.content_filter for reason in _FILTER_FINISH_REASONS},
}
_TOOL_MODES = {"auto": "AUTO", "none": "NONE", "required": "ANY"}

Part = dict[str, Any]
Content = dict[str, Any]


@dataclass(frozen=True)
class WireOptions:
    """Adapter settings that shape the payload."""

    send_sampling_params: bool = False
    streaming: bool = False


@dataclass(frozen=True)
class WirePayload:
    """``generate_content`` arguments: ``model``, ``contents``, and ``config``."""

    model: str
    contents: list[Content]
    config: dict[str, Any] = field(default_factory=dict)

    @property
    def kwargs(self) -> dict[str, Any]:
        return {"model": self.model, "contents": self.contents, "config": self.config}


def _is_synthetic(call_id: str | None) -> bool:
    return not call_id or call_id.startswith(SYNTHETIC_CALL_ID_PREFIX)


def _function_call_part(call: ProviderToolCall) -> Part:
    try:
        parsed = json.loads(call.arguments or "{}")
    except ValueError:
        parsed = {}
    function_call: dict[str, Any] = {
        "name": call.name,
        "args": parsed if isinstance(parsed, dict) else {},
    }
    if not _is_synthetic(call.id):
        function_call["id"] = call.id
    return {"function_call": function_call}


def _function_response_part(message: ChatMessage, name: str) -> Part:
    try:
        parsed = json.loads(message.text)
    except ValueError:
        parsed = None
    response = parsed if isinstance(parsed, dict) else {"result": message.text}
    function_response: dict[str, Any] = {"name": name, "response": response}
    if not _is_synthetic(message.tool_call_id):
        function_response["id"] = message.tool_call_id
    return {"function_response": function_response}


def _text_parts(message: ChatMessage) -> list[Part]:
    if isinstance(message.content, str):
        texts = [message.content]
    else:
        texts = [part.text for part in message.content]
    return [{"text": text} for text in texts if text]


class _Conversation:
    """System text and wire contents."""

    def __init__(self, native_tools: bool) -> None:
        self.native_tools = native_tools
        self.system: list[str] = []
        self.contents: list[Content] = []
        # tool_call_id -> function name, from the latest assistant turn that made the call
        self.call_names: dict[str, str] = {}

    def add(self, message: ChatMessage) -> None:
        if message.role == "system":
            if message.text:
                self.system.append(message.text)
            return
        if message.role == "tool":
            self._add_tool_result(message)
            return
        parts = _text_parts(message)
        if message.role == "assistant" and self.native_tools:
            for call in message.tool_calls:
                self.call_names[call.id] = call.name
                parts.append(_function_call_part(call))
        self._append("model" if message.role == "assistant" else "user", parts)

    def _add_tool_result(self, message: ChatMessage) -> None:
        if not self.native_tools:
            self._append("user", _text_parts(message))
            return
        name = self.call_names.get(message.tool_call_id or "")
        if name is None:
            raise InvalidChatRequestError("tool message answers an unknown tool call")
        part = _function_response_part(message, name)
        last = self.contents[-1] if self.contents else None
        if last is not None and last["role"] == "user" and "function_response" in last["parts"][-1]:
            # Results of parallel function calls go back in one user turn.
            last["parts"].append(part)
        else:
            self.contents.append({"role": "user", "parts": [part]})

    def _append(self, role: str, parts: list[Part]) -> None:
        if parts:
            self.contents.append({"role": role, "parts": parts})


def _conversation(request: ChatCompletionRequest, native_tools: bool) -> _Conversation:
    conversation = _Conversation(native_tools)
    for message in request.effective_messages():
        conversation.add(message)
    return conversation


def _tool_config(tool_choice: str) -> dict[str, Any]:
    mode = _TOOL_MODES.get(tool_choice)
    if mode is not None:
        return {"function_calling_config": {"mode": mode}}
    return {"function_calling_config": {"mode": "ANY", "allowed_function_names": [tool_choice]}}


def build_payload(
    request: ChatCompletionRequest, *, model: str, options: WireOptions
) -> WirePayload:
    """The ``generate_content`` arguments for ``request``."""
    request.validate()
    native_tools = bool(request.tools) and not options.streaming
    conversation = _conversation(request, native_tools)
    config: dict[str, Any] = {}
    if native_tools:
        config["tools"] = [
            {
                "function_declarations": [
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters_json_schema": dict(tool.parameters),
                    }
                    for tool in request.tools
                ]
            }
        ]
        if request.tool_choice is not None:
            config["tool_config"] = _tool_config(request.tool_choice)
    schema = request.response_schema
    if schema is not None and not native_tools:
        config["response_mime_type"] = JSON_MIME_TYPE
        config["response_json_schema"] = dict(schema.schema)
    elif schema is not None:
        conversation.system.append(
            f"{JSON_INSTRUCTION} It must follow this JSON schema: "
            f"{json.dumps(dict(schema.schema), sort_keys=True)}"
        )
    elif request.json_mode and not native_tools:
        config["response_mime_type"] = JSON_MIME_TYPE
    if conversation.system:
        config["system_instruction"] = "\n\n".join(conversation.system)
    if request.max_tokens is not None:
        config["max_output_tokens"] = request.max_tokens
    if options.send_sampling_params:
        config["temperature"] = request.temperature
    return WirePayload(model=model, contents=conversation.contents, config=config)


def _enum_name(value: object) -> str | None:
    raw = getattr(value, "value", value)
    if not isinstance(raw, str) or not raw:
        return None
    return raw


def normalize_stop_reason(finish_reason: object) -> str | None:
    """A Gemini ``finish_reason`` as a ``StopReason`` value; ``None`` when not reported."""
    name = _enum_name(finish_reason)
    if name is None or name == "FINISH_REASON_UNSPECIFIED":
        return None
    return _STOP_REASONS.get(name, StopReason.other).value


def raise_on_block(response: Any) -> None:
    """A blocked prompt or a safety finish carries no usable answer: raise the
    content-filter error (the block reason names the category, never the text)."""
    feedback = getattr(response, "prompt_feedback", None)
    blocked = _enum_name(getattr(feedback, "block_reason", None))
    if blocked is not None and blocked != "BLOCKED_REASON_UNSPECIFIED":
        raise ProviderContentFilterError(f"Gemini blocked the prompt ({blocked})")
    for candidate in getattr(response, "candidates", None) or []:
        reason = _enum_name(getattr(candidate, "finish_reason", None))
        if reason in _FILTER_FINISH_REASONS:
            raise ProviderContentFilterError(f"Gemini withheld the answer ({reason})")


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return max(0, value)


@dataclass(frozen=True)
class UsageCounts:
    """Usage in the provider-neutral sense: ``prompt_tokens`` includes cached content and
    tool-use prompt tokens; ``completion_tokens`` includes thinking tokens (billed as
    output). Gemini writes its implicit cache itself, so no cache-write count exists."""

    prompt_tokens: int | None
    completion_tokens: int | None
    cached_tokens: int


def usage_counts(usage: Any) -> UsageCounts:
    """Map a ``usage_metadata`` object; missing counts are ``None`` (or 0 for cache)."""
    if usage is None:
        return UsageCounts(None, None, 0)
    prompt = _int(getattr(usage, "prompt_token_count", None))
    tool_prompt = _int(getattr(usage, "tool_use_prompt_token_count", None)) or 0
    candidates = _int(getattr(usage, "candidates_token_count", None))
    thoughts = _int(getattr(usage, "thoughts_token_count", None)) or 0
    completion = None if candidates is None and not thoughts else (candidates or 0) + thoughts
    return UsageCounts(
        prompt_tokens=None if prompt is None else prompt + tool_prompt,
        completion_tokens=completion,
        cached_tokens=_int(getattr(usage, "cached_content_token_count", None)) or 0,
    )


@dataclass(frozen=True)
class ParsedResponse:
    content: str
    tool_calls: tuple[ProviderToolCall, ...]
    stop_reason: str | None


def candidate_parts(response: Any) -> list[Any]:
    """The parts of the first candidate (Gemini returns one unless asked for more)."""
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return []
    content = getattr(candidates[0], "content", None)
    return list(getattr(content, "parts", None) or [])


def part_text(part: Any) -> str | None:
    """The answer text of a part; ``None`` for thought and non-text parts."""
    if getattr(part, "thought", None):
        return None
    text = getattr(part, "text", None)
    return text if isinstance(text, str) and text else None


def finish_reason(response: Any) -> object:
    candidates = getattr(response, "candidates", None) or []
    return getattr(candidates[0], "finish_reason", None) if candidates else None


def parse_response(response: Any) -> ParsedResponse:
    """Text, function calls, and stop reason of a ``generate_content`` response."""
    texts: list[str] = []
    calls: list[ProviderToolCall] = []
    for part in candidate_parts(response):
        text = part_text(part)
        if text is not None:
            texts.append(text)
            continue
        function_call = getattr(part, "function_call", None)
        name = getattr(function_call, "name", None)
        if not isinstance(name, str) or not name:
            continue
        call_id = getattr(function_call, "id", None)
        calls.append(
            ProviderToolCall(
                id=call_id
                if isinstance(call_id, str) and call_id
                else f"{SYNTHETIC_CALL_ID_PREFIX}{len(calls)}",
                name=name,
                arguments=json.dumps(getattr(function_call, "args", None) or {}),
            )
        )
    stop_reason = normalize_stop_reason(finish_reason(response))
    if calls and stop_reason == StopReason.end_turn.value:
        # Gemini reports STOP after function calls; callers expect tool_use.
        stop_reason = StopReason.tool_use.value
    return ParsedResponse("".join(texts).strip(), tuple(calls), stop_reason)
