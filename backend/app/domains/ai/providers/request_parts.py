"""Provider-neutral parts of a chat completion request and result (R11-04).

``ChatCompletionRequest`` (``protocols.py``) carries these optional parts: a conversation of
``ChatMessage`` items, native tools (``ProviderToolSpec``), prompt-cache breakpoints
(``CacheHint``), and a structured output schema (``ResponseSchema``). Results carry the
``ProviderToolCall`` items a model asked for and a ``StopReason``.

Validation errors name the offending field only; they never echo message text, tool
arguments, or schemas, so they are safe to log.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

MessageRole = Literal["system", "user", "assistant", "tool"]
CacheTarget = Literal["system", "tools", "message"]

_MESSAGE_ROLES: frozenset[str] = frozenset({"system", "user", "assistant", "tool"})
_CACHE_TARGETS: frozenset[str] = frozenset({"system", "tools", "message"})
# Tool names every supported provider accepts (OpenAI, Anthropic, Gemini).
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# ``tool_choice`` modes; any other value must name a declared tool.
TOOL_CHOICE_MODES: frozenset[str] = frozenset({"auto", "none", "required"})


class InvalidChatRequestError(ValueError):
    """A chat completion request combines its optional parts inconsistently."""


class StopReason(StrEnum):
    """Why the model stopped, mapped from each provider's own vocabulary."""

    end_turn = "end_turn"
    max_tokens = "max_tokens"
    tool_use = "tool_use"
    content_filter = "content_filter"
    other = "other"


@dataclass(frozen=True)
class ContentPart:
    """One text block of a message (a block is the unit Anthropic attaches cache control to)."""

    text: str
    type: Literal["text"] = "text"


@dataclass(frozen=True)
class ProviderToolCall:
    """A tool call the model asked for. ``arguments`` is the JSON text the model produced;
    callers parse and validate it against the tool's schema before running anything."""

    id: str
    name: str
    arguments: str = "{}"


@dataclass(frozen=True)
class ChatMessage:
    """One conversation turn. ``tool`` messages answer the call named by ``tool_call_id``;
    ``assistant`` messages may carry the ``tool_calls`` the model made."""

    role: MessageRole
    content: str | tuple[ContentPart, ...] = ""
    tool_call_id: str | None = None
    tool_calls: tuple[ProviderToolCall, ...] = ()

    def __post_init__(self) -> None:
        if self.role not in _MESSAGE_ROLES:
            raise InvalidChatRequestError("message role is not supported")
        if self.role == "tool" and not self.tool_call_id:
            raise InvalidChatRequestError("tool message requires tool_call_id")
        if self.tool_calls and self.role != "assistant":
            raise InvalidChatRequestError("only assistant messages carry tool_calls")

    @property
    def text(self) -> str:
        """The message text, with content parts joined by blank lines."""
        if isinstance(self.content, str):
            return self.content
        return "\n\n".join(part.text for part in self.content)


def _empty_object_schema() -> dict[str, object]:
    return {"type": "object", "properties": {}}


@dataclass(frozen=True)
class ProviderToolSpec:
    """A tool offered to the model: name, description, and a JSON Schema for its input.
    Hashed by name (names are unique within a request); equality compares every field."""

    name: str
    description: str = ""
    parameters: Mapping[str, object] = field(default_factory=_empty_object_schema)

    def __post_init__(self) -> None:
        if not _TOOL_NAME_RE.fullmatch(self.name):
            raise InvalidChatRequestError("tool name must be 1-64 letters, digits, _ or -")

    def __hash__(self) -> int:
        return hash((ProviderToolSpec, self.name))


@dataclass(frozen=True)
class CacheHint:
    """A prompt-cache breakpoint: after the system message, after the tool list, or after
    ``messages[message_index]``. ``message_index`` counts positions in ``request.messages``,
    before ``system_message`` is put first on the wire, so adapters must shift it by one when
    they send ``system_message`` as a message. ``ttl_seconds`` ``None`` keeps the provider
    default."""

    target: CacheTarget = "system"
    message_index: int | None = None
    ttl_seconds: int | None = None


@dataclass(frozen=True)
class ResponseSchema:
    """JSON Schema the answer must follow; ``strict`` asks the provider to enforce it.
    Hashed by name; equality compares every field."""

    name: str
    schema: Mapping[str, object]
    strict: bool = True

    def __post_init__(self) -> None:
        if not _TOOL_NAME_RE.fullmatch(self.name):
            raise InvalidChatRequestError(
                "response schema name must be 1-64 letters, digits, _ or -"
            )

    def __hash__(self) -> int:
        return hash((ResponseSchema, self.name))


def _validate_tool_choice(tool_choice: str | None, tool_names: set[str]) -> None:
    if tool_choice is None or tool_choice in {"auto", "none"}:
        return
    if tool_choice == "required":
        if not tool_names:
            raise InvalidChatRequestError("tool_choice 'required' needs at least one tool")
        return
    if tool_choice not in tool_names:
        raise InvalidChatRequestError("tool_choice names a tool that is not declared")


def _validate_cache_hint(hint: CacheHint, *, message_count: int, has_tools: bool) -> None:
    if hint.target not in _CACHE_TARGETS:
        raise InvalidChatRequestError("cache hint target is not supported")
    if hint.ttl_seconds is not None and hint.ttl_seconds <= 0:
        raise InvalidChatRequestError("cache hint ttl_seconds must be positive")
    if hint.target == "tools" and not has_tools:
        raise InvalidChatRequestError("cache hint on tools needs at least one tool")
    if hint.target == "message":
        index = hint.message_index
        if index is None or not 0 <= index < message_count:
            raise InvalidChatRequestError("cache hint message_index is out of range")
    elif hint.message_index is not None:
        raise InvalidChatRequestError("cache hint message_index applies to messages only")


def validate_request_parts(
    *,
    messages: Sequence[ChatMessage],
    tools: Sequence[ProviderToolSpec],
    tool_choice: str | None,
    cache_hints: Sequence[CacheHint],
) -> None:
    """Reject inconsistent combinations of the optional request parts."""
    tool_names = {tool.name for tool in tools}
    if len(tool_names) != len(tools):
        raise InvalidChatRequestError("tool names must be unique")
    _validate_tool_choice(tool_choice, tool_names)
    for hint in cache_hints:
        _validate_cache_hint(hint, message_count=len(messages), has_tools=bool(tools))
