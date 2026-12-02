"""Anthropic stream events as ``ChatCompletionChunk`` items (R11-05).

``message_start`` carries the model and the input usage (prompt, cache read, cache write);
``content_block_delta`` text deltas carry the answer; ``message_delta`` carries the stop
reason and the final output token count. Thinking, tool-input, ping, and stop events carry
nothing a chunk reports and are skipped. A ``refusal`` stop raises the content-filter error.
"""

from __future__ import annotations

from typing import Any

from app.domains.ai.providers.anthropic.wire import (
    normalize_stop_reason,
    raise_on_refusal,
    usage_counts,
)
from app.domains.ai.providers.protocols import ChatCompletionChunk


def _message_start(event: Any) -> ChatCompletionChunk:
    message = getattr(event, "message", None)
    counts = usage_counts(getattr(message, "usage", None))
    model = getattr(message, "model", None)
    return ChatCompletionChunk(
        prompt_tokens=counts.prompt_tokens,
        cached_prompt_tokens=counts.cached_tokens,
        cache_write_tokens=counts.cache_write_tokens,
        model=str(model) if model else None,
    )


def _text_delta(event: Any) -> ChatCompletionChunk | None:
    delta = getattr(event, "delta", None)
    if getattr(delta, "type", None) != "text_delta":
        return None
    text = getattr(delta, "text", None)
    if not isinstance(text, str) or not text:
        return None
    return ChatCompletionChunk(text_delta=text)


def _message_delta(event: Any) -> ChatCompletionChunk:
    stop_reason = getattr(getattr(event, "delta", None), "stop_reason", None)
    raise_on_refusal(stop_reason)
    usage = getattr(event, "usage", None)
    counts = usage_counts(usage)
    # message_delta reports input usage only on newer API versions; keep message_start's
    # counts when it does not.
    reports_input = getattr(usage, "input_tokens", None) is not None
    return ChatCompletionChunk(
        prompt_tokens=counts.prompt_tokens if reports_input else None,
        completion_tokens=counts.completion_tokens,
        cached_prompt_tokens=counts.cached_tokens if reports_input else None,
        cache_write_tokens=counts.cache_write_tokens if reports_input else None,
        finish_reason=normalize_stop_reason(stop_reason),
    )


def parse_stream_event(event: Any) -> ChatCompletionChunk | None:
    """One stream event as a chunk; ``None`` for events that carry nothing to report."""
    kind = getattr(event, "type", None)
    if kind == "message_start":
        return _message_start(event)
    if kind == "content_block_delta":
        return _text_delta(event)
    if kind == "message_delta":
        return _message_delta(event)
    return None
