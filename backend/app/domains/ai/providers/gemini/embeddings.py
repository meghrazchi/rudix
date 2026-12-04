"""``GeminiEmbeddingProvider``: text embeddings on Gemini ``embed_content`` (R11-06).

- The model must be in the embedding catalogue (``GEMINI_EMBEDDING_MODELS``); its dimension
  is sent as ``output_dimensionality`` and every returned vector is checked against it, so a
  vector of another size never reaches the index (R11-08 stores the dimension with it).
- Texts are sent in batches of at most ``batch_size`` (the API takes up to 100 per call) and
  returned in input order; a batch that returns another number of vectors is an error.
- Vectors are L2-normalised: Gemini normalises only full-size output, and a smaller
  ``output_dimensionality`` returns unnormalised vectors.
- The Gemini Developer API reports no token usage for embeddings, so ``prompt_tokens`` is
  estimated as characters / 4 (the stream-usage estimate the chat path uses).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from time import perf_counter
from typing import Any, Protocol

from app.domains.ai.providers.call_tracing import traced_embedding
from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.gemini.error_mapping import AuthFailureHook, raise_safely
from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse

_CHARS_PER_TOKEN = 4


class GeminiModelsLike(Protocol):
    async def generate_content(self, **kwargs: Any) -> Any: ...

    async def generate_content_stream(self, **kwargs: Any) -> Any: ...

    async def embed_content(self, **kwargs: Any) -> Any: ...


class _AsyncClientLike(Protocol):
    @property
    def models(self) -> GeminiModelsLike: ...


class GeminiClientLike(Protocol):
    """``google.genai.Client``: the adapters use its async surface (``client.aio``)."""

    @property
    def aio(self) -> _AsyncClientLike: ...


def _normalised(values: Sequence[float]) -> list[float]:
    vector = [float(value) for value in values]
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return vector
    return [value / norm for value in vector]


def estimate_tokens(texts: Sequence[str]) -> int:
    return sum(math.ceil(len(text) / _CHARS_PER_TOKEN) for text in texts)


class GeminiEmbeddingProvider:
    """EmbeddingProvider backed by Gemini ``embed_content``."""

    def __init__(
        self,
        *,
        client: GeminiClientLike,
        model_name: str,
        dimensions: Mapping[str, int],
        batch_size: int = 100,
        on_auth_failure: AuthFailureHook | None = None,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        self._client = client
        self._model_name = model_name
        self._dimensions = dict(dimensions)
        self._batch_size = batch_size
        self._on_auth_failure = on_auth_failure

    def dimension_for(self, model: str) -> int:
        """The catalogue dimension of ``model``; a model outside the catalogue is refused."""
        dimension = self._dimensions.get(model)
        if dimension is None:
            raise UnsupportedCapabilityError(
                "Gemini embedding model is not in the catalogue (GEMINI_EMBEDDING_MODELS)"
            )
        return dimension

    async def _embed_batch(self, model: str, texts: list[str], dimension: int) -> list[list[float]]:
        try:
            response = await self._client.aio.models.embed_content(
                model=model,
                contents=texts,
                config={"output_dimensionality": dimension},
            )
        except Exception as exc:
            await raise_safely(exc, self._on_auth_failure)
        embeddings = list(getattr(response, "embeddings", None) or [])
        if len(embeddings) != len(texts):
            raise InvalidProviderResponseError(
                f"Gemini returned {len(embeddings)} embeddings for {len(texts)} texts"
            )
        vectors: list[list[float]] = []
        for embedding in embeddings:
            values = getattr(embedding, "values", None) or []
            if len(values) != dimension:
                raise InvalidProviderResponseError(
                    f"Gemini returned a {len(values)}-dimensional embedding; "
                    f"{dimension} was expected"
                )
            vectors.append(_normalised(values))
        return vectors

    @traced_embedding("gemini")
    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        model = request.model or self._model_name
        dimension = self.dimension_for(model)
        texts = list(request.texts)
        started = perf_counter()
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = texts[start : start + self._batch_size]
            vectors.extend(await self._embed_batch(model, batch, dimension))
        tokens = estimate_tokens(texts)
        return EmbeddingResponse(
            vectors=vectors,
            model=model,
            prompt_tokens=tokens,
            total_tokens=tokens,
            latency_ms=int((perf_counter() - started) * 1000),
        )
