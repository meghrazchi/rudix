"""Every Qdrant search and delete path filters on ``organization_id`` (1.0.0, C1, R10-04).

The filters are inspected as built, for each shape a chat scope mode resolves to (``all`` is
``None``; ``uploaded``, ``collections``, and explicit documents are lists; an empty
collection or connector scope is ``[]``, which must never reach Qdrant). The keyword path's
SQL is checked the same way, and the result-side guards drop a point of another
organisation even if a filter were ever missing.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from qdrant_client.http.models import FieldCondition, Filter, MatchAny, MatchValue
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.chat.schemas.chat import SourceScopeRequest
from app.domains.chat.services.keyword_search_query import (
    KeywordSearchPlan,
    build_keyword_search_statement,
    row_belongs_to,
)
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.chat.services.source_scope_service import SourceScopeService
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.documents.services.qdrant_filters import build_organization_filter
from app.domains.documents.services.qdrant_service import QdrantService
from app.models.collection import Collection
from app.models.organization import Organization
from app.models.user import User

pytestmark = pytest.mark.isolation

ORG = UUID("11111111-1111-4111-8111-111111111111")
OTHER_ORG = UUID("22222222-2222-4222-8222-222222222222")
DOC_A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
DOC_B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def _org_condition(query_filter: Filter) -> FieldCondition:
    conditions = [
        condition
        for condition in (query_filter.must or [])
        if isinstance(condition, FieldCondition) and condition.key == "organization_id"
    ]
    assert len(conditions) == 1, query_filter
    return conditions[0]


def _assert_org_scoped(query_filter: Any, organization_id: UUID = ORG) -> None:
    assert isinstance(query_filter, Filter)
    condition = _org_condition(query_filter)
    assert condition.match == MatchValue(value=str(organization_id))
    # Nothing may widen the organisation condition.
    assert not query_filter.should
    assert not query_filter.min_should


def _document_condition(query_filter: Filter) -> FieldCondition | None:
    for condition in query_filter.must or []:
        if isinstance(condition, FieldCondition) and condition.key == "document_id":
            return condition
    return None


class _Point:
    def __init__(self, payload: dict[str, Any], score: float = 0.9) -> None:
        self.payload = payload
        self.score = score


def _payload(organization_id: UUID, document_id: UUID) -> dict[str, Any]:
    return {
        "organization_id": str(organization_id),
        "document_id": str(document_id),
        "chunk_id": str(uuid4()),
        "filename": "doc.pdf",
        "text": "chunk text",
        "page_number": 1,
    }


class _AsyncClient:
    def __init__(self, points: list[_Point] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._points = points or []

    async def query_points(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return type("Response", (), {"points": self._points})()


class _SyncClient:
    def __init__(self, points: list[_Point] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._points = points or []

    def search(self, **kwargs: Any) -> list[_Point]:
        self.calls.append(kwargs)
        return self._points


def _service() -> QueryRetrievalService:
    return QueryRetrievalService(qdrant_collection="documents", vector_size=3)


# Shapes the scope modes resolve to: all, one explicit document, a collection or uploaded set.
_SCOPES: list[tuple[str, list[UUID] | None]] = [
    ("all", None),
    ("documents", [DOC_A]),
    ("collections", [DOC_A, DOC_B]),
]


@pytest.mark.parametrize(("mode", "document_ids"), _SCOPES)
async def test_async_vector_search_filters_on_the_organisation(
    mode: str, document_ids: list[UUID] | None
) -> None:
    client = _AsyncClient()
    await _service().aretrieve_candidates(
        query_vector=[0.1, 0.2, 0.3],
        organization_id=ORG,
        document_ids=document_ids,
        initial_top_k=5,
        qdrant_client=client,
        index_versions=["v1"],
    )
    (call,) = client.calls
    _assert_org_scoped(call["query_filter"])
    condition = _document_condition(call["query_filter"])
    if document_ids is None:
        assert condition is None, mode
    elif len(document_ids) == 1:
        assert condition is not None and condition.match == MatchValue(value=str(DOC_A))
    else:
        assert condition is not None
        assert condition.match == MatchAny(any=[str(d) for d in document_ids])


@pytest.mark.parametrize(("mode", "document_ids"), _SCOPES)
def test_sync_vector_search_filters_on_the_organisation(
    mode: str, document_ids: list[UUID] | None
) -> None:
    client = _SyncClient()
    _service().retrieve_candidates(
        query_vector=[0.1, 0.2, 0.3],
        organization_id=ORG,
        document_ids=document_ids,
        initial_top_k=5,
        qdrant_client=client,  # type: ignore[arg-type]
        index_version="v1",
    )
    (call,) = client.calls
    _assert_org_scoped(call["query_filter"])


async def test_an_empty_scope_never_reaches_qdrant() -> None:
    async_client, sync_client = _AsyncClient(), _SyncClient()
    service = _service()
    assert (
        await service.aretrieve_candidates(
            query_vector=[0.1, 0.2, 0.3],
            organization_id=ORG,
            document_ids=[],
            initial_top_k=5,
            qdrant_client=async_client,
        )
        == []
    )
    assert (
        service.retrieve_candidates(
            query_vector=[0.1, 0.2, 0.3],
            organization_id=ORG,
            document_ids=[],
            initial_top_k=5,
            qdrant_client=sync_client,  # type: ignore[arg-type]
        )
        == []
    )
    assert async_client.calls == [] and sync_client.calls == []


async def test_points_of_another_organisation_or_document_are_dropped() -> None:
    points = [
        _Point(_payload(ORG, DOC_A)),
        _Point(_payload(OTHER_ORG, DOC_A)),
        _Point({**_payload(ORG, DOC_A), "organization_id": ""}),
        _Point(_payload(ORG, DOC_B)),
    ]
    candidates = await _service().aretrieve_candidates(
        query_vector=[0.1, 0.2, 0.3],
        organization_id=ORG,
        document_ids=[DOC_A],
        initial_top_k=5,
        qdrant_client=_AsyncClient(points),
    )
    assert [(c.document_id, c.chunk_id) for c in candidates] == [
        (DOC_A, UUID(points[0].payload["chunk_id"]))
    ]


def test_the_filter_builder_refuses_an_empty_organisation() -> None:
    with pytest.raises(ValueError):
        build_organization_filter(organization_id="  ")


# --- write, delete, count, and reuse paths ----------------------------------------------


class _RecordingQdrantService(QdrantService):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[tuple[str, dict[str, Any]]] = []

    async def _request(self, operation: str, **kwargs: Any) -> Any:
        self.requests.append((operation, kwargs))
        if operation == "scroll":
            return [], None
        if operation == "count":
            return type("Count", (), {"count": 0})()
        return None


async def test_delete_count_and_reuse_paths_filter_on_the_organisation() -> None:
    service = _RecordingQdrantService()
    await service.delete_document_points(
        organization_id=ORG, document_id=DOC_A, collection_name="documents"
    )
    await service.delete_stale_document_points(
        organization_id=ORG,
        document_id=DOC_A,
        index_version="v1",
        ingest_run_id="run-1",
        collection_name="documents",
    )
    await service.count_document_points(
        organization_id=ORG, document_id=DOC_A, index_version="v1", collection_name="documents"
    )
    await service.find_reusable_vectors(
        organization_id=ORG,
        embedding_model="text-embedding-3-small",
        chunk_hashes=["h1"],
        collection_name="documents",
    )
    filters = {
        operation: kwargs.get("points_selector")
        or kwargs.get("count_filter")
        or kwargs.get("scroll_filter")
        for operation, kwargs in service.requests
    }
    assert set(filters) == {"delete", "count", "scroll"}
    for operation, kwargs in service.requests:
        query_filter = (
            kwargs.get("points_selector")
            or kwargs.get("count_filter")
            or kwargs.get("scroll_filter")
        )
        _assert_org_scoped(query_filter)
        if operation in {"delete", "count"}:
            condition = _document_condition(query_filter)
            assert condition is not None and condition.match == MatchValue(value=str(DOC_A))


async def test_delete_in_every_generation_filters_on_the_organisation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.domains.vector_index.services import generation_service

    async def _targets() -> list[str]:
        return ["documents_g1", "documents_g2"]

    async def _no_org_collections(_org: UUID) -> list[str]:
        return []

    from app.domains.vector_index.services import org_index_service

    monkeypatch.setattr(generation_service, "resolve_delete_collections", _targets)
    monkeypatch.setattr(org_index_service, "delete_collections", _no_org_collections)
    service = _RecordingQdrantService()
    await service.delete_document_points(organization_id=ORG, document_id=DOC_A)
    assert [kwargs["collection_name"] for _, kwargs in service.requests] == [
        "documents_g1",
        "documents_g2",
    ]
    for _, kwargs in service.requests:
        _assert_org_scoped(kwargs["points_selector"])


async def test_delete_reaches_org_generations_with_the_flag_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # R11-08: an organization that switched before FEATURE_ENABLE_ORG_MODEL_CREDENTIALS was
    # turned off keeps points in its own collections; deleting a document must reach them.
    from app.core.config import settings
    from app.domains.vector_index.services import generation_service, org_index_service
    from app.models.org_embedding_generation import OrgEmbeddingGeneration

    async def _targets() -> list[str]:
        return ["documents"]

    async def _load(_org: UUID) -> list[OrgEmbeddingGeneration]:
        return [
            OrgEmbeddingGeneration(
                id=uuid4(),
                organization_id=ORG,
                generation=1,
                embedding_provider="gemini",
                embedding_model="m",
                vector_size=6,
                collection_name="documents_org_gemini_m_d6",
                state="active",
            )
        ]

    organization_deletes: list[dict[str, Any]] = []

    async def _delete_org_points(_self: QdrantService, **kwargs: Any) -> bool:
        organization_deletes.append(kwargs)
        return True

    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    monkeypatch.setattr(generation_service, "resolve_delete_collections", _targets)
    monkeypatch.setattr(org_index_service.registry, "_load", _load)
    monkeypatch.setattr(QdrantService, "delete_organization_points", _delete_org_points)
    org_index_service.registry.invalidate()
    service = _RecordingQdrantService()
    try:
        await service.delete_document_points(organization_id=ORG, document_id=DOC_A)
    finally:
        org_index_service.registry.invalidate()
    assert [kwargs["collection_name"] for _, kwargs in service.requests] == ["documents"]
    assert [kwargs["collection_name"] for kwargs in organization_deletes] == [
        "documents_org_gemini_m_d6"
    ]
    _assert_org_scoped(organization_deletes[0]["points_selector"])


# --- keyword path -----------------------------------------------------------------------


@pytest.mark.parametrize("tenant_column", [False, True])
@pytest.mark.parametrize(("mode", "document_ids"), _SCOPES)
def test_keyword_search_sql_filters_on_the_organisation(
    tenant_column: bool, mode: str, document_ids: list[UUID] | None
) -> None:
    statement = build_keyword_search_statement(
        plan=KeywordSearchPlan(
            multilingual=False,
            tenant_column=tenant_column,
            candidate_limit=100,
            question_config="english",
        ),
        query="annual leave",
        organization_id=ORG,
        document_ids=document_ids,
        top_k=5,
        index_version=None,
        index_versions=["v1"],
    )
    compiled = statement.compile()
    sql = str(compiled)
    column = "document_chunks.organization_id" if tenant_column else "documents.organization_id"
    assert f"{column} = :organization_id_1" in sql
    assert compiled.params["organization_id_1"] == ORG
    if document_ids is not None:
        assert "document_chunks.document_id IN" in sql, mode


def test_keyword_rows_of_another_organisation_are_dropped() -> None:
    assert row_belongs_to({"document_organization_id": ORG, "chunk_organization_id": None}, ORG)
    assert row_belongs_to({"document_organization_id": ORG, "chunk_organization_id": ORG}, ORG)
    assert not row_belongs_to(
        {"document_organization_id": OTHER_ORG, "chunk_organization_id": None}, ORG
    )
    assert not row_belongs_to(
        {"document_organization_id": ORG, "chunk_organization_id": OTHER_ORG}, ORG
    )


# --- scope modes resolve inside the organisation ----------------------------------------


async def test_scope_modes_never_resolve_documents_of_another_organisation(
    db_session: AsyncSession,
) -> None:
    org = Organization(name="Scope A", slug=f"scope-a-{uuid4().hex[:8]}")
    other = Organization(name="Scope B", slug=f"scope-b-{uuid4().hex[:8]}")
    db_session.add_all([org, other])
    await db_session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"scope-{uuid4().hex[:8]}",
        email=f"scope-{uuid4().hex[:8]}@example.com",
    )
    other_user = User(
        organization_id=other.id,
        external_auth_id=f"scope-{uuid4().hex[:8]}",
        email=f"scope-{uuid4().hex[:8]}@example.com",
    )
    db_session.add_all([user, other_user])
    await db_session.flush()
    repository = DocumentRepository()
    own = await repository.create_document(
        db_session,
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="own.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"scope/{uuid4()}.pdf",
        status="indexed",
    )
    await repository.create_document(
        db_session,
        organization_id=other.id,
        uploaded_by_user_id=other_user.id,
        filename="foreign.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"scope/{uuid4()}.pdf",
        status="indexed",
    )
    foreign_collection = Collection(organization_id=other.id, name="Foreign")
    db_session.add(foreign_collection)
    await db_session.commit()

    service = SourceScopeService()

    async def _resolve(scope: SourceScopeRequest | None) -> list[UUID] | None:
        result = await service.resolve_document_ids(
            db_session,
            organization_id=org.id,
            user_id=user.id,
            user_roles=["member"],
            source_scope=scope,
        )
        return result.document_ids

    assert await _resolve(None) is None
    assert await _resolve(SourceScopeRequest(mode="all")) is None
    assert await _resolve(SourceScopeRequest(mode="uploaded")) == [own.id]
    assert await _resolve(SourceScopeRequest(mode="collections")) == []
    assert (
        await _resolve(
            SourceScopeRequest(mode="collections", collection_ids=[str(foreign_collection.id)])
        )
        == []
    )
    assert await _resolve(SourceScopeRequest(mode="connector_sources")) == []
