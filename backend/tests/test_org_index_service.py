"""Organization index state, cache, and helpers (1.1.0, R11-08): unit level."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from qdrant_client.http.exceptions import UnexpectedResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.tenant_context import tenant_context_scope
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.documents.services.qdrant_service import QdrantService
from app.domains.vector_index.repositories import org_generations as repo
from app.domains.vector_index.services import org_index_service as svc
from app.domains.vector_index.services import org_reindex_service as builder
from app.domains.vector_index.services.generation_service import GenerationTarget
from app.models.org_embedding_generation import OrgEmbeddingGeneration
from app.workers.ingestion.stages import embed_generations

pytestmark = pytest.mark.isolation


def _row(state: str, generation: int, size: int = 6, collection: str = "c") -> Any:
    return OrgEmbeddingGeneration(
        id=uuid4(),
        organization_id=ORG,
        generation=generation,
        embedding_provider="gemini",
        embedding_model=f"m{generation}",
        vector_size=size,
        collection_name=f"{collection}{generation}",
        state=state,
    )


ORG = uuid4()


@pytest.fixture(autouse=True)
def _enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    svc.registry.invalidate()


def test_state_targets_and_vector_fallback() -> None:
    state = svc.build_state(
        ORG,
        [
            _row("retired", 1, size=4),
            _row("retired", 2, size=5),
            _row("active", 3),
            _row("building", 4, size=7),
            _row("dropped", 5),
            _row("failed", 6, size=8),
        ],
    )
    assert state.active is not None and state.active.generation == 3
    assert state.active.organization_id == ORG and state.active.embedding_provider == "gemini"
    assert [t.generation for t in state.retired] == [2, 1]
    # A failed build may hold points: deletes reach it, queries never read it.
    assert [t.generation for t in state.failed] == [6]
    assert state.delete_collections == ["c3", "c2", "c1", "c4", "c6"]
    assert state.target_for_vector(8) is None
    assert state.target_for_vector(6) is state.active
    assert state.target_for_vector(4) is state.retired[1]
    assert state.target_for_vector(9) is None
    assert svc.build_state(ORG, []).target_for_vector(6) is None


def test_collection_name_is_the_index_identity() -> None:
    name = svc.collection_name("Gemini", "text/Embed 2", 768)
    assert name == f"{settings.qdrant_collection}_org_gemini_text_embed_2_d768"


async def test_registry_cache_refresh_failure_and_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loads: list[Any] = []

    async def _load(organization_id: Any) -> list[Any]:
        loads.append(organization_id)
        if len(loads) == 3:
            raise RuntimeError("database down")
        return [_row("active", 1)]

    registry = svc.OrgIndexRegistry()
    monkeypatch.setattr(registry, "_load", _load)
    monkeypatch.setattr(settings, "vector_index_registry_cache_seconds", 60.0)
    first = await registry.state(ORG)
    assert await registry.state(ORG) is first and len(loads) == 1  # cached
    assert await registry.state(ORG, force=True) is not None and len(loads) == 2
    # A failed refresh keeps the last state.
    stale = await registry.state(ORG, force=True)
    assert stale is not None and stale.active is not None and len(loads) == 3
    # Without a previous state the failure propagates.
    other = uuid4()
    monkeypatch.setattr(registry, "_load", lambda _org: _raise())
    with pytest.raises(RuntimeError):
        await registry.state(other)
    # Off: nothing is read or returned.
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    assert await registry.state(ORG) is None and registry.cached(ORG) is None
    assert await svc.org_state(None) is None


async def _raise() -> list[Any]:
    raise RuntimeError("database down")


async def test_registry_bounds_its_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    registry = svc.OrgIndexRegistry()

    async def _load(_org: Any) -> list[Any]:
        return []

    monkeypatch.setattr(registry, "_load", _load)
    monkeypatch.setattr(svc, "_CACHE_MAX_ENTRIES", 2)
    first, second, third = uuid4(), uuid4(), uuid4()
    for org in (first, second, third):
        await registry.state(org)
    assert registry.cached(first) is None and registry.cached(third) is not None


async def test_registry_reads_in_a_session_bound_to_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.db import session as db_session_module
    from app.models.organization import Organization

    org = Organization(name="Org", slug=f"org-{uuid4().hex[:8]}")
    other = Organization(name="Other", slug=f"org-{uuid4().hex[:8]}")
    db_session.add_all([org, other])
    await db_session.flush()
    for owner, state in ((org.id, "active"), (other.id, "building")):
        db_session.add(
            OrgEmbeddingGeneration(
                organization_id=owner,
                generation=1,
                embedding_provider="gemini",
                embedding_model="m",
                vector_size=6,
                collection_name=f"c_{state}",
                state=state,
            )
        )
    await db_session.commit()

    class _Factory:
        def __call__(self) -> Any:
            return _Ctx()

    class _Ctx:
        async def __aenter__(self) -> AsyncSession:
            return db_session

        async def __aexit__(self, *_: Any) -> None:
            return None

    monkeypatch.setattr(db_session_module, "SessionLocal", _Factory())
    state = await svc.registry.state(org.id)
    assert state is not None and state.active is not None and state.building is None
    assert state.active.organization_id == org.id  # never the other organization's rows
    assert await svc.write_targets(org.id) == [state.active]
    assert await svc.delete_collections(org.id) == ["c_active"]
    with tenant_context_scope(org.id):
        assert svc.current_read_target() == state.active
    assert svc.current_state() is None  # no tenant bound
    other_state = await svc.registry.state(other.id)
    assert other_state is not None and await svc.write_targets(other.id) is None


def test_provider_for_uses_the_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.ai.providers.factory import default_provider_factory

    sentinel = object()
    monkeypatch.setattr(
        default_provider_factory, "get_embedding_provider", lambda key: (key, sentinel)
    )
    assert svc.provider_for("gemini") == ("gemini", sentinel)


async def test_delete_collections_without_state(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _load(_org: Any) -> list[Any]:
        return []

    monkeypatch.setattr(svc.registry, "_load", _load)
    assert await svc.delete_collections(ORG) == []


async def test_delete_collections_reads_rows_with_the_flag_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # An organization that switched before the flag was turned off still has points in its
    # collections; document deletes must reach them (F143), while reads stay off.
    async def _load(_org: Any) -> list[Any]:
        return [_row("active", 2), _row("retired", 1)]

    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    monkeypatch.setattr(svc.registry, "_load", _load)
    assert await svc.delete_collections(ORG) == ["c2", "c1"]
    assert await svc.write_targets(ORG) is None
    assert svc.registry.cached(ORG) is None
    with tenant_context_scope(ORG):
        assert svc.current_read_target() is None


async def test_delete_collections_flag_off_read_failure_keeps_platform_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    monkeypatch.setattr(svc.registry, "_load", lambda _org: _raise())
    assert await svc.delete_collections(ORG) == []


async def test_record_document_updates_an_existing_row(db_session: AsyncSession) -> None:
    from app.models.document import Document
    from app.models.organization import Organization
    from app.models.user import User

    org = Organization(name="Org", slug=f"org-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"u-{uuid4().hex[:6]}",
        email=f"{uuid4().hex[:6]}@example.com",
        display_name="U",
    )
    db_session.add(user)
    await db_session.flush()
    document = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="a.txt",
        file_type="txt",
        storage_bucket="documents",
        storage_object_key="k",
        status="indexed",
    )
    db_session.add(document)
    row = await repo.create(
        db_session,
        organization_id=org.id,
        generation=1,
        embedding_provider="gemini",
        embedding_model="m",
        vector_size=6,
        collection_name="c",
        requested_by_id=None,
        documents_total=1,
    )
    kwargs = {"organization_id": org.id, "generation_id": row.id, "document_id": document.id}
    await repo.record_document(db_session, point_count=1, **kwargs)
    await repo.record_document(db_session, point_count=3, **kwargs)
    assert await repo.count_done(db_session, organization_id=org.id, generation_id=row.id) == 1
    assert await repo.forget_document(db_session, **kwargs) == 1
    # Another organization's id never matches the row.
    assert (
        await repo.forget_document(
            db_session, organization_id=uuid4(), generation_id=row.id, document_id=document.id
        )
        == 0
    )


class _Client:
    def __init__(self, status: int | None = None) -> None:
        self.status = status
        self.calls: list[dict[str, Any]] = []

    def delete(self, **kwargs: Any) -> None:
        self.calls.append(kwargs)
        if self.status is not None:
            raise UnexpectedResponse(self.status, "err", b"", None)  # type: ignore[arg-type]


async def test_delete_organization_points(monkeypatch: pytest.MonkeyPatch) -> None:
    service = QdrantService()
    with pytest.raises(ValueError):
        await service.delete_organization_points(collection_name="c")
    client = _Client()
    monkeypatch.setattr(QdrantService, "_client", staticmethod(lambda: client))
    assert await service.delete_organization_points(collection_name="c", organization_id=ORG)
    selector = client.calls[0]["points_selector"]
    assert selector.must[0].key == "organization_id"
    assert selector.must[0].match.value == str(ORG)
    missing = _Client(404)
    monkeypatch.setattr(QdrantService, "_client", staticmethod(lambda: missing))
    assert not await service.delete_organization_points(collection_name="c", organization_id=ORG)
    broken = _Client(500)
    monkeypatch.setattr(QdrantService, "_client", staticmethod(lambda: broken))
    with pytest.raises(UnexpectedResponse):
        await service.delete_organization_points(collection_name="c", organization_id=ORG)


def test_build_progress_as_dict() -> None:
    progress = builder.OrgBuildProgress(organization_id=ORG, generation_id=ORG, pages=2)
    assert progress.as_dict()["pages"] == 2 and progress.as_dict()["activated"] is False


async def test_activate_and_platform_drop_edge_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.vector_index.services import generation_service

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *_: Any) -> None:
            return None

        def begin(self) -> _Session:
            return self

    async def _list(*_: Any, **__: Any) -> list[Any]:
        return [SimpleNamespace(id=ORG, state="failed")]

    monkeypatch.setattr(builder, "_session", lambda _org: _Session())
    monkeypatch.setattr(builder.repo, "list_for_org", _list)
    assert not await builder.activate(organization_id=ORG, generation_id=ORG, qdrant_service=None)

    async def _snapshot(**_: Any) -> Any:
        return SimpleNamespace(building=None)

    monkeypatch.setattr(generation_service.registry, "snapshot", _snapshot)
    await builder._drop_platform_building_points(ORG, qdrant_service=None)


async def test_evaluation_runs_never_touch_organization_generations() -> None:
    ctx: Any = SimpleNamespace(options=SimpleNamespace(vector_collection="eval"))
    assert await embed_generations.resolve_targets(ctx) is None
    assert await embed_generations.forget_in_org_building(ctx, SimpleNamespace()) == 0


def test_explicit_collection_wins_over_the_organization_target() -> None:
    target = GenerationTarget(
        collection_name="own",
        embedding_model="m",
        vector_size=6,
        organization_id=ORG,
        embedding_provider="gemini",
    )
    svc.registry._entries[ORG] = (1e18, svc.OrgIndexState(organization_id=ORG, active=target))
    with tenant_context_scope(ORG):
        explicit = QueryRetrievalService(qdrant_collection="pinned")
        assert explicit._org_target() is None and explicit.qdrant_collection == "pinned"
        follows = QueryRetrievalService()
        assert follows.qdrant_collection == "own"
