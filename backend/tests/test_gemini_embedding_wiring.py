"""Gemini embeddings end to end (R11-06): with ``EMBEDDING_DEFAULT_PROVIDER=gemini`` the
ingestion embedding service, the chunker, the vector-index target, and the query path all
send ``GEMINI_EMBEDDING_MODEL``, never ``OPENAI_EMBEDDING_MODEL``. No network."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from test_gemini_embeddings import _EmbedClient, _EmbedModels

from app.core.config import settings
from app.core.settings.ai_providers import default_embedding_model_name
from app.domains.ai.profile import service as profile_service
from app.domains.ai.profile.schemas import TaskType
from app.domains.ai.providers.gemini.embeddings import GeminiEmbeddingProvider
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.embedding_service import EmbeddingService
from app.domains.vector_index.services import generation_service

_GEMINI_MODEL = "gemini-embedding-001"
_DIMENSION = 4


@dataclass
class _Chunk:
    id: UUID
    text: str
    token_count: int


@pytest.fixture
def gemini_embeddings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "embedding_default_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_embedding_model", _GEMINI_MODEL)
    monkeypatch.setattr(settings, "openai_embedding_model", "text-embedding-3-small")
    monkeypatch.setattr(settings, "qdrant_vector_size", _DIMENSION)


def _gemini_provider(models: _EmbedModels) -> GeminiEmbeddingProvider:
    # The provider's own default is deliberately different: the request model must win.
    return GeminiEmbeddingProvider(
        client=_EmbedClient(models),
        model_name="provider-default",
        dimensions={_GEMINI_MODEL: _DIMENSION},
    )


def test_default_embedding_model_name_follows_the_provider() -> None:
    fake = SimpleNamespace(
        embedding_default_provider="openai",
        openai_embedding_model=" text-embedding-3-small ",
        gemini_embedding_model="gemini-embedding-001",
    )
    assert default_embedding_model_name(fake) == "text-embedding-3-small"
    assert default_embedding_model_name(fake, " Gemini ") == "gemini-embedding-001"
    fake.embedding_default_provider = "gemini"
    assert default_embedding_model_name(fake) == "gemini-embedding-001"
    # Local keeps OPENAI_EMBEDDING_MODEL until R11-08; doubles without the provider field
    # resolve to OPENAI_EMBEDDING_MODEL.
    assert default_embedding_model_name(fake, "local") == "text-embedding-3-small"
    assert default_embedding_model_name(SimpleNamespace(openai_embedding_model="m")) == "m"


@pytest.mark.usefixtures("gemini_embeddings")
async def test_embedding_service_sends_the_gemini_model() -> None:
    models = _EmbedModels(_DIMENSION)
    service = EmbeddingService(provider=_gemini_provider(models))
    chunks = [_Chunk(id=uuid4(), text=text, token_count=2) for text in ("alpha", "beta")]

    result = await service.embed_chunks(chunks=chunks)

    assert service.model_name == _GEMINI_MODEL
    assert service.provider_type == "gemini"
    assert models.calls and all(call["model"] == _GEMINI_MODEL for call in models.calls)
    assert result.model_name == _GEMINI_MODEL
    assert result.vector_dimension == _DIMENSION
    assert set(result.vectors_by_chunk_id) == {chunk.id for chunk in chunks}


@pytest.mark.usefixtures("gemini_embeddings")
async def test_query_path_embeds_with_the_gemini_model(monkeypatch: pytest.MonkeyPatch) -> None:
    # Legacy mode (no generation registry loaded): the target is the default model.
    monkeypatch.setattr(generation_service.registry, "cached", lambda: None)
    monkeypatch.setattr(
        "app.domains.chat.services.query_retrieval_service.configured_alias", lambda: None
    )
    models = _EmbedModels(_DIMENSION)
    service = QueryRetrievalService(embedding_provider=_gemini_provider(models))

    vector, _ = await service.embed_query(question="What is the retention period?")

    assert generation_service.legacy_target().embedding_model == _GEMINI_MODEL
    assert service.embedding_model == _GEMINI_MODEL
    assert [call["model"] for call in models.calls] == [_GEMINI_MODEL]
    assert len(vector) == _DIMENSION


@pytest.mark.usefixtures("gemini_embeddings")
def test_chunker_and_env_profile_record_the_gemini_model() -> None:
    assert ChunkingService().embedding_model == _GEMINI_MODEL

    resolved = profile_service._env_default_for_task(TaskType.embeddings)
    assert resolved.provider_type == "gemini"
    assert resolved.base_model == _GEMINI_MODEL
