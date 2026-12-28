"""Prompt layout for provider prompt caching (R12-04).

With ``PROMPT_CACHE_LAYOUT_ENABLED`` every prompt that carries document text is sent as

1. a system message with the static rules and output schema (the same for every request
   with the same template), marked as a cache breakpoint (``CacheHint(target="system")``:
   Anthropic ``cache_control``; OpenAI and Gemini cache stable prefixes on their own), then
2. a user message that opens with the request's boundary declaration, followed by the
   retrieved context and the question.

The boundary stays random per request and stays around untrusted text; only its position
changes. Off (the default), requests keep the legacy layout byte for byte.

``prompt_cache_key`` is a hash of the organization and the system message, so OpenAI routes
an organization's requests with the same template to the same cache without the key naming
either.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Literal

from app.core.token_profile import token_flag
from app.domains.ai.providers.protocols import CacheHint, ChatCompletionRequest, ResponseSchema
from app.domains.chat.services.answer_prompt_layout import (
    LEAN_ANSWER_PROMPT_VERSION,
    LEGACY_ANSWER_PROMPT_VERSION,
)
from app.domains.chat.services.untrusted_context import (
    declare_boundary,
    with_untrusted_rule,
    with_untrusted_system_rule,
)

if TYPE_CHECKING:
    from app.domains.chat.services.answer_output import ParsedCitation
    from app.domains.chat.services.source_markers import MarkerSpec

_CACHE_KEY_PREFIX = "rudix-"
_CACHE_KEY_DIGEST_CHARS = 40


def prompt_cache_layout_enabled() -> bool:
    return token_flag("prompt_cache_layout_enabled")


def prompt_cache_key(organization_id: object | None, system_message: str) -> str | None:
    """Stable per organization and system message; ``None`` without an organization."""
    if organization_id is None:
        return None
    digest = sha256(f"{organization_id}\n{system_message}".encode()).hexdigest()
    return f"{_CACHE_KEY_PREFIX}{digest[:_CACHE_KEY_DIGEST_CHARS]}"


@dataclass(frozen=True)
class PromptLayout:
    """A generation prompt: ``system_message`` ``None`` is the legacy layout (the whole
    prompt in ``prompt`` and the LLM service's default system message).

    ``citation_refs`` (R12-05, lean prompt) maps each short context reference (``c1``) to the
    full citation the server joins back after generation."""

    prompt: str
    system_message: str | None = None
    cache_key: str | None = None
    citation_refs: Mapping[str, ParsedCitation] | None = None
    # The source markers the prompt asks for; ``None`` when it asks for none.
    source_markers: MarkerSpec | None = None

    @property
    def cacheable(self) -> bool:
        return self.system_message is not None

    @property
    def prompt_format(self) -> Literal["lean", "legacy"]:
        """``lean`` when the lean answer prompt was built (R12-05), else ``legacy``."""
        return "lean" if self.citation_refs is not None else "legacy"

    @property
    def prompt_format_version(self) -> int:
        """The built-in answer prompt format version (1 legacy, 2 lean)."""
        if self.citation_refs is not None:
            return LEAN_ANSWER_PROMPT_VERSION
        return LEGACY_ANSWER_PROMPT_VERSION

    def llm_kwargs(self) -> dict[str, Any]:
        """Extra ``LLMService`` arguments; empty for the legacy layout and prompt, so callers
        and test doubles that predate R12-04 keep working."""
        kwargs: dict[str, Any] = {}
        if self.system_message is not None:
            kwargs["system_message"] = self.system_message
            if self.cache_key is not None:
                kwargs["prompt_cache_key"] = self.cache_key
        if self.citation_refs is not None:
            kwargs["citation_refs"] = self.citation_refs
        if self.source_markers is not None:
            kwargs["source_markers"] = self.source_markers
        return kwargs


def cacheable_request(
    *,
    prompt: str,
    system_message: str,
    model: str = "",
    temperature: float = 0.0,
    json_mode: bool = True,
    max_tokens: int | None = None,
    cache_key: str | None = None,
    response_schema: ResponseSchema | None = None,
) -> ChatCompletionRequest:
    """A request whose system message is a cache breakpoint."""
    return ChatCompletionRequest(
        prompt=prompt,
        model=model,
        temperature=temperature,
        json_mode=json_mode,
        max_tokens=max_tokens,
        system_message=system_message,
        cache_hints=[CacheHint(target="system")],
        prompt_cache_key=cache_key,
        response_schema=response_schema,
    )


def untrusted_completion_request(
    *,
    prompt: str,
    system_message: str,
    boundary: str,
    model: str = "",
    temperature: float = 0.0,
    json_mode: bool = True,
    max_tokens: int | None = None,
) -> ChatCompletionRequest:
    """The request of an auxiliary call whose ``prompt`` carries document text wrapped in
    ``boundary`` markers. Legacy layout: the boundary rule is appended to the system message.
    Cache layout: the system message gets the boundary-free rule and the cache breakpoint,
    and the prompt opens with the boundary declaration."""
    if not prompt_cache_layout_enabled():
        return ChatCompletionRequest(
            prompt=prompt,
            model=model,
            temperature=temperature,
            json_mode=json_mode,
            max_tokens=max_tokens,
            system_message=with_untrusted_rule(system_message, boundary),
        )
    return cacheable_request(
        prompt=declare_boundary(prompt, boundary),
        system_message=with_untrusted_system_rule(system_message),
        model=model,
        temperature=temperature,
        json_mode=json_mode,
        max_tokens=max_tokens,
    )
