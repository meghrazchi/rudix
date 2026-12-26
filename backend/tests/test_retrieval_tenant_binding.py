"""Retrieval outside the chat pipeline binds the tenant (1.1.0, R11-08).

Agent tools, MCP, and evaluation runs may call ``QueryRetrievalService`` with no tenant bound.
The organization's own embedding generation depends on the tenant context, so without the
binding they would silently embed with the platform model and search the platform index.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.core.config import settings
from app.db.tenant_context import get_current_tenant_id
from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.vector_index.services import org_index_service as svc
from app.domains.vector_index.services.generation_service import GenerationTarget
from app.workers.evaluation import target as target_module

pytestmark = pytest.mark.isolation

ORG = uuid4()
DOC = uuid4()
OWN = GenerationTarget(
    collection_name="documents_org_gemini_own_d3",
    embedding_model="own-model",
    vector_size=3,
    organization_id=ORG,
    embedding_provider="gemini",
)


class _OwnProvider:
    def __init__(self) -> None:
        self.models: list[str] = []

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        self.models.append(request.model)
        return EmbeddingResponse(
            vectors=[[0.1, 0.2, 0.3]],
            model=request.model,
            prompt_tokens=2,
            total_tokens=2,
            latency_ms=1,
        )


def _point() -> Any:
    return SimpleNamespace(
        score=0.9,
        payload={
            "organization_id": str(ORG),
            "document_id": str(DOC),
            "chunk_id": str(uuid4()),
            "filename": "a.txt",
            "text": "annual leave",
        },
    )


class _AsyncClient:
    def __init__(self) -> None:
        self.collections: list[str] = []

    async def query_points(self, **kwargs: Any) -> Any:
        self.collections.append(kwargs["collection_name"])
        return SimpleNamespace(points=[_point()])


class _SyncClient:
    def __init__(self) -> None:
        self.collections: list[str] = []

    def search(self, **kwargs: Any) -> list[Any]:
        self.collections.append(kwargs["collection_name"])
        return [_point()]


@pytest.fixture(autouse=True)
def _own_generation(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "qdrant_store_parent_text", True)
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")
    provider = _OwnProvider()
    monkeypatch.setattr(svc, "provider_for", lambda _key: provider)
    svc.registry.invalidate()
    svc.registry._entries[ORG] = (1e18, svc.OrgIndexState(organization_id=ORG, active=OWN))
    yield provider
    svc.registry.invalidate()


async def test_embed_and_retrieve_without_a_bound_tenant_uses_the_own_index(
    _own_generation: _OwnProvider,
) -> None:
    assert get_current_tenant_id() is None
    client = _AsyncClient()
    result = await QueryRetrievalService().embed_and_retrieve(
        question="leave?",
        organization_id=ORG,
        document_ids=None,
        initial_top_k=3,
        qdrant_client=client,  # type: ignore[arg-type]
    )
    assert _own_generation.models == ["own-model"]
    assert client.collections == [OWN.collection_name]
    assert result.embedding_model == "own-model"
    assert [c.document_id for c in result.candidates] == [DOC]
    assert get_current_tenant_id() is None  # restored


async def test_aretrieve_candidates_without_a_bound_tenant_searches_the_own_index() -> None:
    client = _AsyncClient()
    candidates = await QueryRetrievalService().aretrieve_candidates(
        query_vector=[0.1, 0.2, 0.3],
        organization_id=ORG,
        document_ids=None,
        initial_top_k=3,
        qdrant_client=client,  # type: ignore[arg-type]
    )
    assert client.collections == [OWN.collection_name] and len(candidates) == 1


def test_sync_retrieve_without_a_bound_tenant_searches_the_own_index() -> None:
    client = _SyncClient()
    candidates = QueryRetrievalService().retrieve_candidates(
        query_vector=[0.1, 0.2, 0.3],
        organization_id=ORG,
        document_ids=None,
        initial_top_k=3,
        qdrant_client=client,  # type: ignore[arg-type]
    )
    assert client.collections == [OWN.collection_name] and len(candidates) == 1


async def test_evaluation_questions_run_bound_to_the_run_organization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def _pipeline(**kwargs: Any) -> Any:
        seen.append((get_current_tenant_id(), kwargs["organization_id"]))
        return SimpleNamespace(details={}, answer_relevance_score=None)

    from app.domains.evaluations.schemas.agent_task import DATASET_TYPE_RAG
    from app.workers import evaluation_tasks

    monkeypatch.setattr(evaluation_tasks, "_evaluate_question_pipeline_async", _pipeline)
    ctx: Any = SimpleNamespace(
        owner_organization_id=ORG,
        log_organization_id=str(ORG),
        user_id=None,
        evaluation_run_id="run",
        request_id=None,
        run_config=None,
        llm_service=None,
        prompt_template_content=None,
        prompt_template_metadata=None,
        resolved_profile=None,
        pipeline_principal=None,
        dataset_type=DATASET_TYPE_RAG,
    )
    target: Any = SimpleNamespace(
        label="baseline",
        chunking_strategy=None,
        chunking_profile_id=None,
        profile_version=None,
        profile_source="default",
    )
    question: Any = SimpleNamespace(
        id=uuid4(),
        question="q",
        expected_answer=None,
        expected_document_id=None,
        expected_page_number=None,
    )
    computed, ok = await target_module._evaluate_one(
        ctx,
        target=target,
        index_version="v1",
        question=question,
        retrieval_service=None,
        offload_blocking=False,
    )
    assert ok and seen == [(ORG, ORG)]
    assert computed.details["chunking_target"]["label"] == "baseline"
    assert get_current_tenant_id() is None


def test_topic_detectors_embed_with_the_provider_of_the_target() -> None:
    provider: Any = object()
    assert (
        QueryRetrievalService(embedding_provider=provider).target_embedding_provider() is provider
    )
