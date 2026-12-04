"""``AnthropicChatProvider``: chat completions on the Anthropic Messages API (R11-05).

Request mapping is in ``wire.py``, stream events in ``streaming.py``, and SDK errors in
``error_mapping.py``. An authentication failure (401) calls ``on_auth_failure`` once before
the error is raised, so the owner of the credential (R11-07) can mark it ``invalid``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from time import perf_counter
from typing import Any, NoReturn, Protocol

from app.core.logging import get_logger
from app.domains.ai.providers.anthropic.error_mapping import translate_error
from app.domains.ai.providers.anthropic.streaming import parse_stream_event
from app.domains.ai.providers.anthropic.wire import (
    WireOptions,
    build_payload,
    parse_message,
    raise_on_refusal,
    usage_counts,
)
from app.domains.ai.providers.errors import ProviderAuthenticationError
from app.domains.ai.providers.openai.streaming import close_stream
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
)

logger = get_logger("ai.providers.anthropic")

AuthFailureHook = Callable[[], Awaitable[None]]


class _MessagesEndpointLike(Protocol):
    async def create(self, **kwargs: Any) -> Any: ...


class AnthropicClientLike(Protocol):
    @property
    def messages(self) -> _MessagesEndpointLike: ...


class AnthropicChatProvider:
    """ChatCompletionProvider (and streaming provider) backed by the Messages API."""

    def __init__(
        self,
        *,
        client: AnthropicClientLike,
        model_name: str,
        max_output_tokens: int,
        send_sampling_params: bool = False,
        forced_tool_choice: bool = False,
        on_auth_failure: AuthFailureHook | None = None,
    ) -> None:
        self._client = client
        self._model_name = model_name
        self._max_output_tokens = max_output_tokens
        self._send_sampling_params = send_sampling_params
        self._forced_tool_choice = forced_tool_choice
        self._on_auth_failure = on_auth_failure

    def _options(self, *, streaming: bool) -> WireOptions:
        return WireOptions(
            max_output_tokens=self._max_output_tokens,
            send_sampling_params=self._send_sampling_params,
            forced_tool_choice=self._forced_tool_choice,
            streaming=streaming,
        )

    async def _raise(self, exc: Exception) -> NoReturn:
        error = translate_error(exc)
        if isinstance(error, ProviderAuthenticationError) and self._on_auth_failure is not None:
            try:
                await self._on_auth_failure()
            except Exception as hook_exc:
                logger.warning(
                    "anthropic.auth_failure_hook_failed error=%s", type(hook_exc).__name__
                )
        if error is exc:
            raise error
        raise error from exc

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        model = request.model or self._model_name
        payload = build_payload(request, model=model, options=self._options(streaming=False))
        started = perf_counter()
        try:
            message = await self._client.messages.create(**payload.kwargs)
            raise_on_refusal(getattr(message, "stop_reason", None))
        except Exception as exc:
            await self._raise(exc)
        latency_ms = int((perf_counter() - started) * 1000)
        parsed = parse_message(message, json_tool=payload.json_tool)
        counts = usage_counts(getattr(message, "usage", None))
        prompt_tokens = counts.prompt_tokens or 0
        completion_tokens = counts.completion_tokens or 0
        return ChatCompletionResponse(
            content=parsed.content,
            model=str(getattr(message, "model", None) or model),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=latency_ms,
            cached_prompt_tokens=counts.cached_tokens,
            tool_calls=parsed.tool_calls,
            stop_reason=parsed.stop_reason,
            cache_write_tokens=counts.cache_write_tokens,
        )

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        """Stream the completion. Closing this iterator closes the HTTP stream."""
        model = request.model or self._model_name
        payload = build_payload(request, model=model, options=self._options(streaming=True))
        try:
            stream = await self._client.messages.create(**payload.kwargs, stream=True)
        except Exception as exc:
            await self._raise(exc)
        try:
            async for event in stream:
                chunk = parse_stream_event(event)
                if chunk is not None:
                    yield chunk
        except Exception as exc:
            await self._raise(exc)
        finally:
            await close_stream(stream)
