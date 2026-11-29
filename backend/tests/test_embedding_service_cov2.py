"""Provider resolution and rejection paths of ``EmbeddingService``."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest

from app.domains.ai.providers.factory import default_provider_factory
from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse
from app.domains.documents.services.embedding_service import (
    EmbeddingService,
    PermanentEmbeddingError,
    TransientEmbeddingError,
)


@dataclass(frozen=True)
class _Chunk:
    id: UUID
    text: str
    token_count: int


class _Provider:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors
        self.calls = 0

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        self.calls += 1
        return EmbeddingResponse(
            vectors=self.vectors,
            model=request.model,
            prompt_tokens=1,
            total_tokens=1,
            latency_ms=1,
        )


def test_provider_is_resolved_lazily_from_the_factory_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = _Provider([])
    resolved: list[object] = []

    def get_embedding_provider() -> _Provider:
        resolved.append(provider)
        return provider

    monkeypatch.setattr(default_provider_factory, "get_embedding_provider", get_embedding_provider)
    service = EmbeddingService(model_name="m")

    assert resolved == []
    assert service.embedding_provider is provider
    assert service.embedding_provider is provider
    assert len(resolved) == 1


def test_batches_reject_chunks_without_text() -> None:
    service = EmbeddingService(model_name="m", provider=_Provider([]))
    blank = _Chunk(id=uuid4(), text="  \n", token_count=1)
    with pytest.raises(PermanentEmbeddingError, match=f"chunk {blank.id} has empty text"):
        service._build_batches([_Chunk(id=uuid4(), text="ok", token_count=1), blank])


async def test_wrong_vector_count_is_a_permanent_error_and_not_retried() -> None:
    provider = _Provider([[0.1, 0.2]])
    service = EmbeddingService(model_name="m", provider=provider, retry_max_attempts=3)
    batch = [
        _Chunk(id=uuid4(), text="a", token_count=1),
        _Chunk(id=uuid4(), text="b", token_count=1),
    ]

    with pytest.raises(PermanentEmbeddingError, match="expected 2, got 1"):
        await service._embed_single_batch(batch=batch)
    assert provider.calls == 1


async def test_non_positive_retry_budget_fails_without_calling_the_provider() -> None:
    provider = _Provider([[0.1]])
    service = EmbeddingService(model_name="m", provider=provider, retry_max_attempts=-1)

    with pytest.raises(TransientEmbeddingError, match="failed after retries"):
        await service._embed_single_batch(batch=[_Chunk(id=uuid4(), text="a", token_count=1)])
    assert provider.calls == 0
