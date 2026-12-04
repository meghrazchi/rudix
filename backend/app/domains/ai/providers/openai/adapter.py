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
)

from app.domains.ai.providers.call_tracing import traced_embedding
from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderAuthenticationError,
    ProviderInternalError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
    retry_after_from_headers,
)
from app.domains.ai.providers.openai.streaming import (
    build_chat_payload,
    cached_prompt_tokens,
    close_stream,
    parse_stream_chunk,
)
from app.domains.ai.providers.openai.wire import (
    OPENAI_FEATURES,
    WireFeatures,
    normalize_stop_reason,
    parse_tool_calls,
)
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    EmbeddingRequest,
    EmbeddingResponse,
)


def _redact(message: str) -> str:
    """Strip potential credential fragments from error messages."""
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


def _translate_chat_error(exc: Exception) -> Exception:
    """Map an OpenAI SDK error to the provider-neutral error (messages redacted)."""
    if isinstance(exc, RateLimitError):
        return ProviderQuotaExceededError(f"OpenAI rate limit exceeded: {_redact(str(exc))}")
    if isinstance(exc, APITimeoutError):
        return ProviderTimeoutError(f"OpenAI request timed out: {_redact(str(exc))}")
    if isinstance(exc, APIConnectionError):
        return ProviderUnavailableError(f"OpenAI is unreachable: {_redact(str(exc))}")
    if isinstance(exc, AuthenticationError):
        # 401: the key itself was rejected, so an organization key gets marked invalid (R11-07).
        return ProviderAuthenticationError(f"OpenAI rejected the API key: {_redact(str(exc))}")
    if isinstance(exc, PermissionDeniedError):
        # 403: the key is valid but not allowed this model/region; the key stays usable.
        return ProviderPolicyBlockedError(f"OpenAI rejected the request: {_redact(str(exc))}")
    if isinstance(exc, BadRequestError):
        msg = str(exc).lower()
        if "response_format" in msg and ("support" in msg or "not supported" in msg):
            return UnsupportedCapabilityError("Model does not support JSON response_format")
        return InvalidProviderResponseError(f"OpenAI bad request: {_redact(str(exc))}")
    if isinstance(exc, InternalServerError):
        return ProviderInternalError(f"OpenAI internal error: {_redact(str(exc))}")
    if isinstance(exc, OSError):
        return ProviderUnavailableError(f"Network error reaching OpenAI: {_redact(str(exc))}")
    return ProviderInternalError(f"Unexpected OpenAI error: {_redact(str(exc))}")


class _ChatEndpointLike(Protocol):
    async def create(self, **kwargs: object) -> Any: ...


class _ChatClientLike(Protocol):
    completions: _ChatEndpointLike


class OpenAIChatClientLike(Protocol):
    chat: _ChatClientLike


class OpenAIChatProvider:
    """ChatCompletionProvider backed by the OpenAI chat completions API."""

    def __init__(
        self,
        *,
        client: OpenAIChatClientLike,
        model_name: str,
        features: WireFeatures = OPENAI_FEATURES,
    ) -> None:
        self._client = client
        self._model_name = model_name
        self._features = features

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        model = request.model or self._model_name
        payload = build_chat_payload(
            request, model=model, json_mode=request.json_mode, features=self._features
        )

        started = perf_counter()
        try:
            response = await self._client.chat.completions.create(**payload)
        except Exception as exc:
            raise _translate_chat_error(exc) from exc

        latency_ms = int((perf_counter() - started) * 1000)
        choices = getattr(response, "choices", None) or []
        if not choices:
            raise InvalidProviderResponseError("OpenAI response contained no choices")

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
        """Stream the completion (R05-03); usage arrives on the last chunk
        (``stream_options.include_usage``). Closing this iterator closes the HTTP stream."""
        model = request.model or self._model_name
        payload = build_chat_payload(
            request,
            model=model,
            json_mode=request.json_mode,
            features=self._features,
            streaming=True,
        )
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
        try:
            stream = await self._client.chat.completions.create(**payload)
        except Exception as exc:
            raise _translate_chat_error(exc) from exc
        try:
            async for event in stream:
                yield parse_stream_chunk(event)
        except Exception as exc:
            raise _translate_chat_error(exc) from exc
        finally:
            await close_stream(stream)


class _EmbeddingsEndpointLike(Protocol):
    async def create(self, *, model: str, input: list[str]) -> Any: ...


class OpenAIEmbeddingClientLike(Protocol):
    embeddings: _EmbeddingsEndpointLike


class OpenAIEmbeddingProvider:
    """EmbeddingProvider backed by the OpenAI embeddings API."""

    def __init__(self, *, client: OpenAIEmbeddingClientLike, model_name: str) -> None:
        self._client = client
        self._model_name = model_name

    @traced_embedding("openai")
    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        model = request.model or self._model_name
        started = perf_counter()
        try:
            response = await self._client.embeddings.create(model=model, input=request.texts)
        except RateLimitError as exc:
            raise ProviderQuotaExceededError(
                f"OpenAI rate limit exceeded: {_redact(str(exc))}",
                retry_after_seconds=retry_after_from_headers(
                    getattr(getattr(exc, "response", None), "headers", None)
                ),
            ) from exc
        except APITimeoutError as exc:
            raise ProviderTimeoutError(f"OpenAI embedding timed out: {_redact(str(exc))}") from exc
        except APIConnectionError as exc:
            raise ProviderUnavailableError(
                f"OpenAI embeddings unreachable: {_redact(str(exc))}"
            ) from exc
        except AuthenticationError as exc:
            raise ProviderAuthenticationError(
                f"OpenAI rejected the embedding API key: {_redact(str(exc))}"
            ) from exc
        except PermissionDeniedError as exc:
            raise ProviderPolicyBlockedError(
                f"OpenAI rejected the embedding request: {_redact(str(exc))}"
            ) from exc
        except InternalServerError as exc:
            raise ProviderInternalError(
                f"OpenAI embedding internal error: {_redact(str(exc))}"
            ) from exc
        except OSError as exc:
            raise ProviderUnavailableError(
                f"Network error reaching OpenAI embeddings: {_redact(str(exc))}"
            ) from exc
        except Exception as exc:
            raise ProviderInternalError(
                f"Unexpected OpenAI embedding error: {_redact(str(exc))}"
            ) from exc

        latency_ms = int((perf_counter() - started) * 1000)
        n = len(request.texts)
        vectors: list[list[float] | None] = [None] * n
        for item in response.data:
            index = int(item.index)
            if index < 0 or index >= n:
                raise InvalidProviderResponseError(
                    f"OpenAI embedding response index out of range: {index}"
                )
            vectors[index] = [float(v) for v in item.embedding]

        if any(v is None for v in vectors):
            raise InvalidProviderResponseError("OpenAI embedding response is missing vectors")

        usage = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0)) if usage is not None else 0
        total_tokens = (
            int(getattr(usage, "total_tokens", prompt_tokens))
            if usage is not None
            else prompt_tokens
        )

        return EmbeddingResponse(
            vectors=[v for v in vectors if v is not None],
            model=model,
            prompt_tokens=prompt_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
        )
