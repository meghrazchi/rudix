"""``GeminiChatProvider`` and ``GeminiEmbeddingProvider`` on the Gemini Developer API (R11-06).

Request mapping is in ``wire.py``, stream chunks in ``streaming.py``, SDK errors in
``error_mapping.py``, and embeddings in ``embeddings.py``. An authentication failure calls
``on_auth_failure`` once before the error is raised, so the owner of the credential (R11-07)
can mark it ``invalid``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from time import perf_counter

from app.domains.ai.providers.gemini.embeddings import GeminiClientLike, GeminiEmbeddingProvider
from app.domains.ai.providers.gemini.error_mapping import AuthFailureHook, raise_safely
from app.domains.ai.providers.gemini.streaming import parse_stream_chunk
from app.domains.ai.providers.gemini.wire import (
    WireOptions,
    build_payload,
    parse_response,
    raise_on_block,
    usage_counts,
)
from app.domains.ai.providers.openai.streaming import close_stream
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
)

__all__ = ["GeminiChatProvider", "GeminiClientLike", "GeminiEmbeddingProvider"]


class GeminiChatProvider:
    """ChatCompletionProvider (and streaming provider) backed by ``generate_content``."""

    def __init__(
        self,
        *,
        client: GeminiClientLike,
        model_name: str,
        send_sampling_params: bool = False,
        on_auth_failure: AuthFailureHook | None = None,
    ) -> None:
        self._client = client
        self._model_name = model_name
        self._send_sampling_params = send_sampling_params
        self._on_auth_failure = on_auth_failure

    def _options(self, *, streaming: bool) -> WireOptions:
        return WireOptions(send_sampling_params=self._send_sampling_params, streaming=streaming)

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        model = request.model or self._model_name
        payload = build_payload(request, model=model, options=self._options(streaming=False))
        started = perf_counter()
        try:
            response = await self._client.aio.models.generate_content(**payload.kwargs)
            raise_on_block(response)
        except Exception as exc:
            await raise_safely(exc, self._on_auth_failure)
        latency_ms = int((perf_counter() - started) * 1000)
        parsed = parse_response(response)
        counts = usage_counts(getattr(response, "usage_metadata", None))
        prompt_tokens = counts.prompt_tokens or 0
        completion_tokens = counts.completion_tokens or 0
        return ChatCompletionResponse(
            content=parsed.content,
            model=str(getattr(response, "model_version", None) or model),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            latency_ms=latency_ms,
            cached_prompt_tokens=counts.cached_tokens,
            tool_calls=parsed.tool_calls,
            stop_reason=parsed.stop_reason,
        )

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        """Stream the completion. Closing this iterator closes the HTTP stream."""
        model = request.model or self._model_name
        payload = build_payload(request, model=model, options=self._options(streaming=True))
        try:
            stream = await self._client.aio.models.generate_content_stream(**payload.kwargs)
        except Exception as exc:
            await raise_safely(exc, self._on_auth_failure)
        try:
            async for response in stream:
                chunk = parse_stream_chunk(response)
                if chunk is not None:
                    yield chunk
        except Exception as exc:
            await raise_safely(exc, self._on_auth_failure)
        finally:
            await close_stream(stream)
