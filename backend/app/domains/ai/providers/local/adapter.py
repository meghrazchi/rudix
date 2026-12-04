from __future__ import annotations

from collections.abc import AsyncIterator
from time import perf_counter
from typing import Any, Protocol

from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    PermissionDeniedError,
    RateLimitError,
    UnprocessableEntityError,
)

from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderInternalError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.openai.streaming import (
    build_chat_payload,
    cached_prompt_tokens,
    close_stream,
    parse_stream_chunk,
)
from app.domains.ai.providers.openai.wire import (
    LOCAL_FEATURES,
    normalize_stop_reason,
    parse_tool_calls,
)
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
)


def _redact(message: str) -> str:
    for fragment in ("sk-", "Bearer ", "token=", "key=", "secret="):
        if fragment in message:
            idx = message.index(fragment)
            message = message[:idx] + "[REDACTED]"
            break
    return message


def _extract_content(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            text = getattr(item, "text", None)
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
        return "\n".join(parts).strip()
    return ""


def _is_response_format_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "response_format" in msg and ("support" in msg or "not supported" in msg)


def _translate_chat_error(exc: Exception) -> Exception:
    """Map an OpenAI SDK error to the provider-neutral error (messages redacted)."""
    if isinstance(exc, RateLimitError):
        return ProviderQuotaExceededError(f"Local LLM rate limit exceeded: {_redact(str(exc))}")
    if isinstance(exc, APITimeoutError):
        return ProviderTimeoutError(f"Local LLM request timed out: {_redact(str(exc))}")
    if isinstance(exc, APIConnectionError):
        return ProviderUnavailableError(f"Local LLM is unreachable: {_redact(str(exc))}")
    if isinstance(exc, AuthenticationError | PermissionDeniedError):
        return ProviderPolicyBlockedError(f"Local LLM rejected the request: {_redact(str(exc))}")
    if isinstance(exc, BadRequestError):
        if _is_response_format_error(exc):
            return UnsupportedCapabilityError("Local LLM does not support JSON response_format")
        return InvalidProviderResponseError(f"Local LLM bad request: {_redact(str(exc))}")
    if isinstance(exc, InternalServerError):
        return ProviderInternalError(f"Local LLM internal error: {_redact(str(exc))}")
    if isinstance(exc, OSError):
        return ProviderUnavailableError(f"Network error reaching local LLM: {_redact(str(exc))}")
    return ProviderInternalError(f"Unexpected local LLM error: {_redact(str(exc))}")


class _ChatEndpointLike(Protocol):
    async def create(self, **kwargs: object) -> Any: ...


class _ChatClientLike(Protocol):
    completions: _ChatEndpointLike


class LocalLLMClientLike(Protocol):
    chat: _ChatClientLike


class OpenAICompatibleChatProvider:
    """ChatCompletionProvider for OpenAI-compatible local endpoints.

    Compatible with Ollama, vLLM, LocalAI, LiteLLM proxy, and any gateway
    that implements /v1/chat/completions with the OpenAI wire format.

    R11-04: tools, JSON schemas, and content parts vary between local servers, so they are
    not sent (``LOCAL_FEATURES``): tools are dropped, tool results become plain user turns,
    a ``response_schema`` falls back to JSON object mode, and content parts are joined.
    """

    def __init__(
        self,
        *,
        client: LocalLLMClientLike,
        model_name: str,
        json_mode_enabled: bool = True,
    ) -> None:
        self._client = client
        self._model_name = model_name
        self._json_mode_enabled = json_mode_enabled

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        model = request.model or self._model_name
        use_json_mode = request.wants_json and self._json_mode_enabled

        payload = build_chat_payload(
            request, model=model, json_mode=use_json_mode, features=LOCAL_FEATURES
        )

        started = perf_counter()
        try:
            response = await self._client.chat.completions.create(**payload)
        except Exception as exc:
            raise _translate_chat_error(exc) from exc

        latency_ms = int((perf_counter() - started) * 1000)
        choices = getattr(response, "choices", None) or []
        if not choices:
            raise InvalidProviderResponseError("Local LLM response contained no choices")

        message = choices[0].message
        content = _extract_content(message.content)
        resolved_model = str(getattr(response, "model", model))
        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0)) if usage is not None else 0
        completion_tokens = int(getattr(usage, "completion_tokens", 0)) if usage is not None else 0
        total_tokens = (
            int(getattr(usage, "total_tokens", prompt_tokens + completion_tokens))
            if usage is not None
            else prompt_tokens + completion_tokens
        )
        return ChatCompletionResponse(
            content=content,
            model=resolved_model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            cached_prompt_tokens=cached_prompt_tokens(usage),
            tool_calls=parse_tool_calls(message),
            stop_reason=normalize_stop_reason(getattr(choices[0], "finish_reason", None)),
        )

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        """Stream the completion (R05-03). Servers that reject ``stream_options`` get one
        retry without it (then no usage is reported and callers estimate it)."""
        model = request.model or self._model_name
        use_json_mode = request.wants_json and self._json_mode_enabled
        payload = build_chat_payload(
            request,
            model=model,
            json_mode=use_json_mode,
            features=LOCAL_FEATURES,
            streaming=True,
        )
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        try:
            stream = await self._client.chat.completions.create(**payload)
        except (BadRequestError, UnprocessableEntityError) as exc:
            if _is_response_format_error(exc):
                raise _translate_chat_error(exc) from exc
            payload.pop("stream_options", None)
            try:
                stream = await self._client.chat.completions.create(**payload)
            except Exception as retry_exc:
                raise _translate_chat_error(retry_exc) from retry_exc
        except Exception as exc:
            raise _translate_chat_error(exc) from exc
        try:
            async for event in stream:
                yield parse_stream_chunk(event)
        except Exception as exc:
            raise _translate_chat_error(exc) from exc
        finally:
            await close_stream(stream)
