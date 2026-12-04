"""GeminiEmbeddingProvider (R11-06): batching, catalogue dimensions, dimension checks,
normalisation, token estimate, and safe errors. No network."""

from __future__ import annotations

import math
from typing import Any

import pytest
from google.genai import errors as genai_errors
from google.genai import types
from test_gemini_adapter import _Client

from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderAuthenticationError,
    ProviderQuotaExceededError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.gemini.embeddings import GeminiEmbeddingProvider, estimate_tokens
from app.domains.ai.providers.protocols import EmbeddingRequest

_SECRET = "AIzaSyEmbeddingSecret0123456789abcdefgh"


class _EmbedModels:
    """Returns one vector per text: ``[index + 1, 0, ...]`` with ``dimension`` values."""

    def __init__(self, dimension: int, *, short_by: int = 0, wrong_size: bool = False) -> None:
        self.dimension = dimension
        self.short_by = short_by
        self.wrong_size = wrong_size
        self.calls: list[dict[str, Any]] = []
        self._next = 0

    async def embed_content(self, **kwargs: Any) -> types.EmbedContentResponse:
        self.calls.append(kwargs)
        size = self.dimension - 1 if self.wrong_size else self.dimension
        embeddings = []
        for _ in kwargs["contents"][self.short_by :]:
            self._next += 1
            values = [float(self._next)] + [0.0] * (size - 1)
            embeddings.append(types.ContentEmbedding(values=values))
        return types.EmbedContentResponse(embeddings=embeddings)


class _EmbedClient:
    def __init__(self, models: _EmbedModels) -> None:
        self.aio = type("Aio", (), {"models": models})()


def _provider(models: Any, **kwargs: Any) -> GeminiEmbeddingProvider:
    client = models if isinstance(models, _Client) else _EmbedClient(models)
    return GeminiEmbeddingProvider(
        client=client,
        model_name="embed-unit",
        dimensions={"embed-unit": 4, "embed-small": 2},
        **kwargs,
    )


async def test_embeds_in_batches_in_input_order_with_catalogue_dimension() -> None:
    models = _EmbedModels(4)
    provider = _provider(models, batch_size=2)
    texts = ["alpha", "beta", "gamma", "delta", "epsilon"]

    result = await provider.embed(EmbeddingRequest(texts=texts))

    assert [len(call["contents"]) for call in models.calls] == [2, 2, 1]
    assert all(call["config"] == {"output_dimensionality": 4} for call in models.calls)
    assert all(call["model"] == "embed-unit" for call in models.calls)
    assert models.calls[0]["contents"] == ["alpha", "beta"]
    assert len(result.vectors) == 5
    # Each vector is L2-normalised and keeps input order.
    assert all(math.isclose(sum(v * v for v in vec), 1.0) for vec in result.vectors)
    assert result.model == "embed-unit"
    assert result.prompt_tokens == estimate_tokens(texts) == 2 + 1 + 2 + 2 + 2
    assert result.total_tokens == result.prompt_tokens


async def test_request_model_picks_its_own_dimension() -> None:
    models = _EmbedModels(2)

    result = await _provider(models).embed(EmbeddingRequest(texts=["x"], model="embed-small"))

    assert models.calls[0]["model"] == "embed-small"
    assert models.calls[0]["config"] == {"output_dimensionality": 2}
    assert len(result.vectors[0]) == 2


async def test_empty_request_makes_no_call() -> None:
    models = _EmbedModels(4)

    result = await _provider(models).embed(EmbeddingRequest(texts=[]))

    assert result.vectors == [] and result.prompt_tokens == 0
    assert models.calls == []


async def test_model_outside_the_catalogue_is_refused() -> None:
    models = _EmbedModels(4)

    with pytest.raises(UnsupportedCapabilityError, match="GEMINI_EMBEDDING_MODELS"):
        await _provider(models).embed(EmbeddingRequest(texts=["x"], model="unknown"))
    assert models.calls == []


async def test_wrong_dimension_is_rejected() -> None:
    with pytest.raises(InvalidProviderResponseError, match="3-dimensional embedding; 4"):
        await _provider(_EmbedModels(4, wrong_size=True)).embed(EmbeddingRequest(texts=["x"]))


async def test_missing_vectors_are_rejected() -> None:
    with pytest.raises(InvalidProviderResponseError, match="1 embeddings for 2 texts"):
        await _provider(_EmbedModels(4, short_by=1)).embed(EmbeddingRequest(texts=["a", "b"]))


async def test_zero_vector_is_kept_as_is() -> None:
    class _Zero(_EmbedModels):
        async def embed_content(self, **kwargs: Any) -> types.EmbedContentResponse:
            return types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=[0.0] * 4)])

    result = await _provider(_Zero(4)).embed(EmbeddingRequest(texts=["x"]))

    assert result.vectors == [[0.0, 0.0, 0.0, 0.0]]


async def test_response_without_embeddings_is_rejected() -> None:
    provider = _provider(_Client(types.EmbedContentResponse()))

    with pytest.raises(InvalidProviderResponseError):
        await provider.embed(EmbeddingRequest(texts=["x"]))


async def test_sdk_errors_are_mapped_safely_and_auth_calls_hook() -> None:
    calls: list[str] = []

    async def mark_invalid() -> None:
        calls.append("invalid")

    body = {"error": {"code": 401, "message": f"bad key {_SECRET}", "status": "UNAUTHENTICATED"}}
    provider = _provider(
        _Client(error=genai_errors.ClientError(401, body, None)), on_auth_failure=mark_invalid
    )
    with pytest.raises(ProviderAuthenticationError) as caught:
        await provider.embed(EmbeddingRequest(texts=["x"]))
    assert calls == ["invalid"]
    assert _SECRET not in str(caught.value)

    limited = {"error": {"code": 429, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
    provider = _provider(_Client(error=genai_errors.ClientError(429, limited, None)))
    with pytest.raises(ProviderQuotaExceededError):
        await provider.embed(EmbeddingRequest(texts=["x"]))


def test_batch_size_must_be_positive() -> None:
    with pytest.raises(ValueError, match="batch_size"):
        _provider(_EmbedModels(4), batch_size=0)
