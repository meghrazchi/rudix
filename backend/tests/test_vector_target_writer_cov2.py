from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.domains.vector_index.services import target_writer
from app.domains.vector_index.services.generation_service import GenerationTarget

TARGET = GenerationTarget(collection_name="docs_v2", embedding_model="model-b", vector_size=3)


def _row(text: str = "text") -> Any:
    return SimpleNamespace(id=uuid4(), text=text, token_count=2, section_path=None)


class _Qdrant:
    def __init__(self, found: dict[str, list[float]] | None = None, fail: bool = False) -> None:
        self.found = found or {}
        self.fail = fail
        self.lookups = 0
        self.upserts: list[dict[str, Any]] = []

    async def find_reusable_vectors(self, **_kwargs: Any) -> dict[str, list[float]]:
        self.lookups += 1
        if self.fail:
            raise RuntimeError("qdrant down")
        return self.found

    async def upsert_chunks(self, **kwargs: Any) -> str:
        self.upserts.append(kwargs)
        return "upserted"


class _Embedder:
    model_name = "model-b"

    def __init__(self, vectors: dict[Any, list[float]] | None = None) -> None:
        self.vectors = vectors
        self.chunks: list[Any] = []

    async def embed_chunks(self, *, chunks: list[Any]) -> Any:
        self.chunks = chunks
        vectors = self.vectors if self.vectors is not None else {c.id: [0.1] * 3 for c in chunks}
        return SimpleNamespace(
            vectors_by_chunk_id=vectors,
            input_tokens=7,
            total_tokens=9,
            approximate_cost_usd=0.5,
        )


@pytest.mark.asyncio
async def test_lookup_skips_an_empty_batch_and_survives_qdrant_errors() -> None:
    org = uuid4()
    qdrant = _Qdrant()
    assert await target_writer._lookup(qdrant, TARGET, org, []) == {}
    assert qdrant.lookups == 0

    broken = _Qdrant(fail=True)
    assert await target_writer._lookup(broken, TARGET, org, ["h1"]) == {}
    assert broken.lookups == 1


@pytest.mark.asyncio
async def test_embedding_falls_back_to_the_provider_when_reuse_lookup_fails() -> None:
    row = _row("h1")
    embedder = _Embedder()
    write = await target_writer.embed_for_target(
        qdrant_service=_Qdrant(fail=True),
        embedding_service=embedder,
        target=TARGET,
        organization_id=uuid4(),
        rows=[row],
    )
    assert (write.reused, write.embedded) == (0, 1)
    assert write.vectors[row.id] == [0.1, 0.1, 0.1]
    assert (write.input_tokens, write.total_tokens) == (7, 9)
    assert str(write.cost) == "0.5"


@pytest.mark.asyncio
async def test_wrong_dimension_or_incomplete_embeddings_are_rejected() -> None:
    row = _row("h1")
    with pytest.raises(target_writer.TargetDimensionError, match="expected 3, got 2"):
        await target_writer.embed_for_target(
            qdrant_service=_Qdrant(),
            embedding_service=_Embedder({row.id: [0.1, 0.2]}),
            target=TARGET,
            organization_id=uuid4(),
            rows=[row],
        )
    with pytest.raises(target_writer.TargetDimensionError, match="did not cover all chunks"):
        await target_writer.embed_for_target(
            qdrant_service=_Qdrant(),
            embedding_service=_Embedder({}),
            target=TARGET,
            organization_id=uuid4(),
            rows=[row],
        )


@pytest.mark.asyncio
async def test_write_rows_with_nothing_to_write_returns_without_upserting() -> None:
    qdrant = _Qdrant()
    write = await target_writer.write_rows(
        qdrant_service=qdrant,
        embedding_service=_Embedder(),
        target=TARGET,
        document=SimpleNamespace(
            organization_id=uuid4(), uploaded_by_user_id=uuid4(), filename="a.pdf"
        ),
        rows=[],
        parent_text=None,
        ingest_run_id="run-1",
    )
    assert (write.upserted, write.reused, write.embedded) == (0, 0, 0)
    assert write.upsert is None
    assert qdrant.upserts == []
