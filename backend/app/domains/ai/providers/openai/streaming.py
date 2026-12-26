"""Shared helpers for streamed OpenAI-wire chat completions (R05-03).

Used by ``OpenAIChatProvider`` and ``OpenAICompatibleChatProvider``: build the request
payload, turn one ``chat.completion.chunk`` into a ``ChatCompletionChunk``, and close the
provider stream when the consumer stops early (cancellation).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from app.domains.ai.providers.openai.wire import (
    OPENAI_FEATURES,
    WireFeatures,
    apply_tools,
    response_format,
    wire_messages,
)
from app.domains.ai.providers.protocols import ChatCompletionChunk, ChatCompletionRequest


def build_chat_payload(
    request: ChatCompletionRequest,
    *,
    model: str,
    json_mode: bool,
    features: WireFeatures = OPENAI_FEATURES,
    streaming: bool = False,
) -> dict[str, object]:
    """The ``chat.completions.create`` arguments. ``features`` decides which R11-04 parts
    are sent natively; ``cache_hints`` are never sent (OpenAI caches prompts automatically),
    and ``prompt_cache_key`` only where ``features`` allow it (R12-04).

    A streamed request sends no native tools: ``parse_stream_chunk`` does not surface
    tool-call deltas yet, so tools are dropped (tool turns flattened) as for local endpoints."""
    request.validate()
    if streaming:
        features = replace(features, native_tools=False)
    payload: dict[str, object] = {
        "model": model,
        "messages": wire_messages(request, features),
        "temperature": request.temperature,
    }
    apply_tools(payload, request, features)
    fmt = response_format(request, json_mode=json_mode, features=features)
    if fmt is not None:
        payload["response_format"] = fmt
    if request.max_tokens is not None:
        payload["max_tokens"] = request.max_tokens
    if request.prompt_cache_key is not None and features.prompt_cache_key:
        payload["prompt_cache_key"] = request.prompt_cache_key
    if request.seed is not None and features.seed:
        payload["seed"] = request.seed
    return payload


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def _cached_tokens(usage: Any) -> int | None:
    details = getattr(usage, "prompt_tokens_details", None)
    if details is None:
        return None
    return _optional_int(getattr(details, "cached_tokens", None))


def cached_prompt_tokens(usage: Any) -> int:
    """``usage.prompt_tokens_details.cached_tokens`` of a completion; 0 when absent."""
    if usage is None:
        return 0
    return max(0, _cached_tokens(usage) or 0)


def parse_stream_chunk(event: Any) -> ChatCompletionChunk:
    """One wire chunk as a ``ChatCompletionChunk``; a usage-only chunk has no choices."""
    text = ""
    finish_reason: str | None = None
    choices = getattr(event, "choices", None) or []
    if choices:
        choice = choices[0]
        delta = getattr(choice, "delta", None)
        content = getattr(delta, "content", None) if delta is not None else None
        if isinstance(content, str):
            text = content
        reason = getattr(choice, "finish_reason", None)
        finish_reason = str(reason) if reason else None
    usage = getattr(event, "usage", None)
    prompt_tokens = completion_tokens = cached = None
    if usage is not None:
        prompt_tokens = _optional_int(getattr(usage, "prompt_tokens", None))
        completion_tokens = _optional_int(getattr(usage, "completion_tokens", None))
        cached = _cached_tokens(usage)
    model = getattr(event, "model", None)
    return ChatCompletionChunk(
        text_delta=text,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_prompt_tokens=cached,
        model=str(model) if model else None,
        finish_reason=finish_reason,
    )


async def close_stream(stream: Any) -> None:
    """Close an SDK stream (``AsyncStream.close``) or an async generator (``aclose``)."""
    closer = getattr(stream, "close", None) or getattr(stream, "aclose", None)
    if closer is None:
        return
    result = closer()
    if hasattr(result, "__await__"):
        await result
