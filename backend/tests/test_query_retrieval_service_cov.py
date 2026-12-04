from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.ai.providers.protocols import EmbeddingResponse
from app.domains.chat.services import query_index_target as qit
from app.domains.chat.services import query_retrieval_service as qrs
from app.domains.chat.services.query_retrieval_service import (
    QueryRetrievalService,
    RetrievedCandidate,
)
from app.models.document import Document, DocumentChunk
from app.models.organization import Organization
from app.models.user import User

ORG = uuid4()


def point(
    *,
    org: UUID = ORG,
    doc: Any = None,
    chunk: Any = None,
    score: float | None = 0.5,
    **payload: Any,
) -> SimpleNamespace:
    body: dict[str, Any] = {
        "organization_id": str(org),
        "document_id": str(doc or uuid4()),
        "chunk_id": str(chunk or uuid4()),
        "filename": "a.pdf",
        "text": " body ",
        "page_number": 3,
    }
    body.update(payload)
    return SimpleNamespace(payload=body, score=score)


class SyncSearchClient:
    def __init__(self, points: list[Any]) -> None:
        self.points = points
        self.calls: list[dict[str, Any]] = []

    def search(self, **kwargs: Any) -> list[Any]:
        self.calls.append(kwargs)
        return self.points

    def query_points(self, **kwargs: Any) -> Any:
        raise AssertionError


class QueryPointsOnly:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def query_points(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.response


class AsyncClient:
    def __init__(self, response: Any) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def query_points(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.response


def svc(**kw: Any) -> QueryRetrievalService:
    kw.setdefault("qdrant_collection", "col")
    kw.setdefault("embedding_model", "emb")
    kw.setdefault("vector_size", 3)
    return QueryRetrievalService(**kw)


def test_properties_and_setters_override_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    target = SimpleNamespace(embedding_model="reg-model", vector_size=7)
    monkeypatch.setattr(qrs, "cached_read_target", lambda: ("reg-col", target))
    follow = QueryRetrievalService()
    assert (follow.embedding_model, follow.qdrant_collection, follow.vector_size) == (
        "reg-model",
        "reg-col",
        7,
    )
    follow.embedding_model = " m2 "
    follow.qdrant_collection = " c2 "
    follow.vector_size = 9  # type: ignore[assignment]
    assert (follow.embedding_model, follow.qdrant_collection, follow.vector_size) == ("m2", "c2", 9)
    pinned = QueryRetrievalService(embedding_model=" x ", qdrant_collection=" y ", vector_size=4)
    assert (pinned.embedding_model, pinned.qdrant_collection, pinned.vector_size) == ("x", "y", 4)
    assert pinned.search_collection([0.1]) == "y"


def test_search_collection_follows_vector_dimension(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qit, "read_target_for_vector", lambda n: (f"col-{n}", None))
    assert QueryRetrievalService().search_collection([0.0, 0.0]) == "col-2"


@pytest.mark.asyncio
async def test_refresh_and_collection_label(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshots: list[int] = []

    class Registry:
        async def snapshot(self) -> None:
            snapshots.append(1)

    monkeypatch.setattr(qit, "registry", Registry())
    monkeypatch.setattr(qit, "configured_alias", lambda: None)
    await svc().refresh_index_target()
    assert snapshots == []
    monkeypatch.setattr(qit, "configured_alias", lambda: "alias")
    await svc().refresh_index_target()
    assert snapshots == [1]

    monkeypatch.setattr(qrs, "tracing_active", lambda: False)
    assert svc()._collection_label([0.1]) is None
    monkeypatch.setattr(qrs, "tracing_active", lambda: True)
    assert svc()._collection_label([0.1]) == "col"

    def boom(n: int) -> Any:
        raise RuntimeError("no target")

    monkeypatch.setattr(qit, "read_target_for_vector", boom)
    assert QueryRetrievalService()._collection_label([0.1]) is None


def test_resolve_embedding_provider_lazily_uses_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.ai.providers import factory

    sentinel = object()
    monkeypatch.setattr(
        factory.default_provider_factory, "get_embedding_provider", lambda: sentinel
    )
    service = svc()
    assert service._resolve_embedding_provider() is sentinel
    other = object()
    assert svc(embedding_provider=other)._resolve_embedding_provider() is other  # type: ignore[arg-type]


def test_resolve_qdrant_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    client = SyncSearchClient([])
    assert svc(qdrant_client=client)._resolve_qdrant_client() is client
    assert svc(qdrant_client=client)._resolve_async_path_client() is client

    monkeypatch.setattr(qdrant_module, "qdrant_client", None)
    monkeypatch.setattr(qdrant_module, "init_qdrant", lambda: None)
    with pytest.raises(RuntimeError, match="not initialized"):
        svc()._resolve_qdrant_client()

    def init() -> None:
        monkeypatch.setattr(qdrant_module, "qdrant_client", client)

    monkeypatch.setattr(qdrant_module, "init_qdrant", init)
    service = svc()
    assert service._resolve_qdrant_client() is client
    assert service._resolve_qdrant_client() is client

    injected = object()
    monkeypatch.setattr(qdrant_module, "injected_sync_client", lambda: injected)
    assert svc()._resolve_async_path_client() is injected
    shared = object()
    monkeypatch.setattr(qdrant_module, "injected_sync_client", lambda: None)
    monkeypatch.setattr(qdrant_module, "get_async_search_client", lambda: shared)
    assert svc()._resolve_async_path_client() is shared


class FakeProvider:
    def __init__(self, vectors: list[list[float]]) -> None:
        self.vectors = vectors
        self.requests: list[Any] = []

    async def embed(self, request: Any) -> EmbeddingResponse:
        self.requests.append(request)
        return EmbeddingResponse(
            vectors=self.vectors,
            model=request.model,
            prompt_tokens=11,
            total_tokens=11,
            latency_ms=1.0,
        )


@pytest.mark.asyncio
async def test_embed_query(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qit, "configured_alias", lambda: None)
    service = svc()
    with pytest.raises(ValueError, match="question is required"):
        await service.embed_query(question="  ")
    provider = FakeProvider([[0.1, 0.2, 0.3]])
    vector, tokens = await service.embed_query(question="hi", provider=provider)  # type: ignore[arg-type]
    assert vector == [0.1, 0.2, 0.3] and tokens == 11
    assert provider.requests[0].model == "emb"
    pinned, _ = await service.embed_query(
        question="hi",
        provider=FakeProvider([[1.0, 2.0]]),  # type: ignore[arg-type]
        embedding_model="other",
        vector_size=2,
    )
    assert pinned == [1.0, 2.0]
    with pytest.raises(RuntimeError, match="did not include vectors"):
        await service.embed_query(question="hi", provider=FakeProvider([]))  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="expected 3, got 2"):
        await service.embed_query(question="hi", provider=FakeProvider([[1.0, 2.0]]))  # type: ignore[arg-type]


def test_retrieve_candidates_paths() -> None:
    doc = uuid4()
    good = point(doc=doc)
    service = svc()
    with pytest.raises(ValueError, match="at least 1"):
        service.retrieve_candidates(
            query_vector=[0.0], organization_id=ORG, document_ids=None, initial_top_k=0
        )
    assert (
        service.retrieve_candidates(
            query_vector=[0.0], organization_id=ORG, document_ids=[], initial_top_k=3
        )
        == []
    )
    client = SyncSearchClient([good, point(org=uuid4())])
    result = service.retrieve_candidates(
        query_vector=[0.0],
        organization_id=ORG,
        document_ids=[doc],
        initial_top_k=3,
        qdrant_client=client,
    )
    assert [c.document_id for c in result] == [doc]
    assert result[0].text == "body" and result[0].page_number == 3
    assert client.calls[0]["collection_name"] == "col" and client.calls[0]["limit"] == 3

    qp = QueryPointsOnly(SimpleNamespace(points=[good]))
    again = service.retrieve_candidates(
        query_vector=[0.0], organization_id=ORG, document_ids=None, initial_top_k=1,
        qdrant_client=qp,  # type: ignore[arg-type]
    )  # fmt: skip
    assert len(again) == 1 and qp.calls[0]["query"] == [0.0]
    with pytest.raises(RuntimeError, match="no points"):
        service.retrieve_candidates(
            query_vector=[0.0], organization_id=ORG, document_ids=None, initial_top_k=1,
            qdrant_client=QueryPointsOnly(SimpleNamespace()),  # type: ignore[arg-type]
        )  # fmt: skip
    with pytest.raises(AttributeError, match="neither"):
        service.retrieve_candidates(
            query_vector=[0.0], organization_id=ORG, document_ids=None, initial_top_k=1,
            qdrant_client=object(),  # type: ignore[arg-type]
        )  # fmt: skip


def test_to_candidates_filters_and_normalises() -> None:
    service = svc()
    doc = uuid4()
    parent = uuid4()
    results = [
        SimpleNamespace(payload=None, score=0.1),
        point(org=uuid4()),
        SimpleNamespace(payload={"organization_id": str(ORG)}, score=0.1),
        SimpleNamespace(
            payload={"organization_id": str(ORG), "document_id": "bad", "chunk_id": "bad"},
            score=0.1,
        ),
        point(doc=uuid4()),  # not in allowed documents
        point(doc=doc, filename=" "),
        point(doc=doc, text=" "),
        point(
            doc=doc,
            score=None,
            page_number=0,
            section_path=" Intro ",
            chunk_level=1,
            parent_chunk_id=str(parent),
            parent_text=" parent ",
            chunk_type="table",
        ),
        point(doc=doc, parent_chunk_id="nope", chunk_type="weird", section_path=""),
    ]
    out = service._to_candidates(results, ORG, [doc])
    assert len(out) == 2
    first, second = out
    assert first.similarity_score == 0.0 and first.page_number is None
    assert first.section_path == "Intro" and first.chunk_level == 1
    assert first.parent_chunk_id == parent and first.parent_text == "parent"
    assert first.chunk_type == "table"
    assert second.parent_chunk_id is None and second.chunk_type == "text"
    assert second.section_path is None


@pytest.mark.asyncio
async def test_aretrieve_candidates_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qit, "configured_alias", lambda: None)
    monkeypatch.setattr(settings, "qdrant_store_parent_text", True)
    doc = uuid4()
    service = svc()
    with pytest.raises(ValueError, match="at least 1"):
        await service.aretrieve_candidates(
            query_vector=[0.0], organization_id=ORG, document_ids=None, initial_top_k=0
        )
    assert (
        await service.aretrieve_candidates(
            query_vector=[0.0], organization_id=ORG, document_ids=[], initial_top_k=2
        )
        == []
    )
    async_client = AsyncClient(SimpleNamespace(points=[point(doc=doc)]))
    got = await service.aretrieve_candidates(
        query_vector=[0.0],
        organization_id=ORG,
        document_ids=[doc],
        initial_top_k=2,
        index_version="v1",
        qdrant_client=async_client,  # type: ignore[arg-type]
    )
    assert len(got) == 1
    assert async_client.calls[0]["collection_name"] == "col"
    assert async_client.calls[0]["limit"] == 2

    with pytest.raises(RuntimeError, match="no points"):
        await service.aretrieve_candidates(
            query_vector=[0.0], organization_id=ORG, document_ids=None, initial_top_k=1,
            qdrant_client=AsyncClient(SimpleNamespace()),  # type: ignore[arg-type]
        )  # fmt: skip

    threaded = await service.aretrieve_candidates(
        query_vector=[0.0],
        organization_id=ORG,
        document_ids=None,
        initial_top_k=2,
        qdrant_client=SyncSearchClient([point()]),
    )
    assert len(threaded) == 1

    # Without a passed client the shared (injected) one is used.
    monkeypatch.setattr(qdrant_module, "injected_sync_client", lambda: SyncSearchClient([point()]))
    assert (
        len(
            await service.aretrieve_candidates(
                query_vector=[0.0], organization_id=ORG, document_ids=None, initial_top_k=2
            )
        )
        == 1
    )


class Ctx:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def __call__(self) -> Any:
        @asynccontextmanager
        async def cm() -> Any:
            yield self.session

        return cm()


async def seed_parent(db: AsyncSession, text: str) -> tuple[Organization, UUID]:
    org = Organization(name="P", slug=f"p-{uuid4().hex}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"u-{uuid4().hex}", email=f"{uuid4().hex}@e.com"
    )
    db.add(user)
    await db.flush()
    doc = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="p.pdf",
        file_type="pdf",
        storage_bucket="b",
        storage_object_key=f"k/{uuid4()}",
        status="indexed",
        checksum=uuid4().hex * 2,
    )
    db.add(doc)
    await db.flush()
    chunk = DocumentChunk(
        document_id=doc.id,
        organization_id=org.id,
        chunk_index=0,
        text=text,
        token_count=3,
        embedding_model="m",
        index_version="v1",
    )
    db.add(chunk)
    await db.flush()
    return org, chunk.id


def candidate(
    parent: UUID | None, *, level: int = 1, text: str | None = None
) -> RetrievedCandidate:
    return RetrievedCandidate(
        document_id=uuid4(),
        chunk_id=uuid4(),
        filename="f",
        page_number=None,
        text="child",
        similarity_score=0.1,
        chunk_level=level,
        parent_chunk_id=parent,
        parent_text=text,
    )


@pytest.mark.asyncio
async def test_resolve_parent_texts_is_org_scoped(db_session: AsyncSession) -> None:
    org, parent_id = await seed_parent(db_session, "  parent body  ")
    service = svc(session_factory=Ctx(db_session))
    needs = candidate(parent_id)
    flat = candidate(None, level=0)
    has_text = candidate(parent_id, text="kept")
    out = await service.resolve_parent_texts([needs, flat, has_text], organization_id=org.id)
    assert out[0].parent_text == "parent body"
    assert out[1] is flat and out[2].parent_text == "kept"
    # Another organisation never reads this parent.
    foreign = await service.resolve_parent_texts([needs], organization_id=uuid4())
    assert foreign[0].parent_text is None
    # Nothing to resolve returns the same list without opening a session.
    same = [flat]
    assert await service.resolve_parent_texts(same, organization_id=org.id) is same


@pytest.mark.asyncio
async def test_resolve_parent_texts_default_factory(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db import session as db_module

    org, parent_id = await seed_parent(db_session, "from default")
    monkeypatch.setattr(db_module, "SessionLocal", Ctx(db_session))
    out = await svc().resolve_parent_texts([candidate(parent_id)], organization_id=org.id)
    assert out[0].parent_text == "from default"


@pytest.mark.asyncio
async def test_aretrieve_resolves_parent_text_when_not_stored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(qit, "configured_alias", lambda: None)
    monkeypatch.setattr(settings, "qdrant_store_parent_text", False)
    org, parent_id = await seed_parent(db_session, "stored parent")
    child = point(org=org.id, chunk_level=1, parent_chunk_id=str(parent_id))
    out = await svc(session_factory=Ctx(db_session)).aretrieve_candidates(
        query_vector=[0.0],
        organization_id=org.id,
        document_ids=None,
        initial_top_k=2,
        qdrant_client=AsyncClient(SimpleNamespace(points=[child])),  # type: ignore[arg-type]
    )
    assert out[0].parent_text == "stored parent"


@pytest.mark.asyncio
async def test_embed_and_retrieve(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qit, "configured_alias", lambda: None)
    monkeypatch.setattr(settings, "qdrant_store_parent_text", True)
    service = svc()
    result = await service.embed_and_retrieve(
        question="hello",
        organization_id=ORG,
        document_ids=None,
        initial_top_k=2,
        provider=FakeProvider([[0.1, 0.2, 0.3]]),  # type: ignore[arg-type]
        qdrant_client=AsyncClient(SimpleNamespace(points=[point()])),  # type: ignore[arg-type]
    )
    assert result.embedding_model == "emb"
    assert result.embedding_prompt_tokens == 11
    assert result.query_vector == [0.1, 0.2, 0.3]
    assert len(result.candidates) == 1
