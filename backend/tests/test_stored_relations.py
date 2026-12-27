"""Relations kept in PostgreSQL: the sync's writes, the permission-safe reads, removal."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from test_graph_relation_builders_r14_03 import World

from app.application.graph.relation_status import relation_status
from app.core.config import settings
from app.domains.graph.repositories import stored_relation_queries as queries_module
from app.domains.graph.repositories.document_relation_queries import GraphReadFailed
from app.domains.graph.repositories.link_key_repository import LinkKeyRepository
from app.domains.graph.repositories.stored_relation_queries import StoredRelationQueries
from app.domains.graph.repositories.stored_relation_repository import StoredRelationRepository
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services import graph_relation_service as service_module
from app.domains.graph.services.document_relation_read_service import (
    DocumentRelationReadService,
)
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.models.document import Document, DocumentChunk
from app.models.document_relation import DocumentLinkKey, StoredDocumentRelation
from app.workers import graph_relation_tasks as tasks
from app.workers.ingestion import deletion_graph

T = DocumentRelationType


class _Builder:
    name = "fixed"
    relation_types = (T.VERSION_OF, T.REFERENCES, T.IN_COLLECTION)

    def __init__(self) -> None:
        self.rows: list[DocumentRelation] = []

    async def build(self, _session: Any, document: Document) -> list[DocumentRelation]:
        return [r for r in self.rows if str(document.id) in (r.from_id, r.to_id)]


def _relation(
    start: Document, end: Any, kind: T = T.VERSION_OF, confidence: float = 0.9, **properties: Any
) -> DocumentRelation:
    return DocumentRelation(
        organization_id=str(start.organization_id),
        relation_type=kind,
        from_id=str(start.id),
        to_id=str(getattr(end, "id", end)),
        source=RelationSource.METADATA,
        confidence=confidence,
        properties=properties,
    )


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    w = World(db_session)
    await w.org()
    await w.org()
    return w


async def _add(world: World, *relations: DocumentRelation) -> None:
    store = StoredRelationRepository(world.session)
    for relation in relations:
        written = await store.upsert_relations(
            organization_id=relation.organization_id,
            relation_type=relation.relation_type,
            rows=[relation.write_params(frozenset())],
        )
        assert written == 1


async def _rows(world: World) -> list[StoredDocumentRelation]:
    return list((await world.session.execute(select(StoredDocumentRelation))).scalars())


def _reads(world: World) -> StoredRelationQueries:
    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield world.session

    return StoredRelationQueries(factory)


# --- the sync ---------------------------------------------------------------------------


async def test_sync_writes_only_the_difference(world: World) -> None:
    new, old, other = [await world.doc() for _ in range(3)]
    builder = _Builder()
    builder.rows = [
        _relation(new, old, anchor="v1", note=None),
        _relation(new, other, T.REFERENCES),
        # Membership of a collection is a row of its own table already.
        _relation(new, uuid4(), T.IN_COLLECTION),
    ]
    service = GraphRelationService([builder])

    async def sync() -> tuple[int, int, int, int]:
        result = await service.sync_document(world.session, new.organization_id, new.id)
        assert result.status.value == "synced"
        return result.created, result.updated, result.deleted, result.unchanged

    assert await sync() == (2, 0, 0, 0)
    assert await sync() == (0, 0, 0, 2)
    builder.rows[0] = _relation(new, old, confidence=0.5)
    assert await sync() == (0, 1, 0, 1)
    builder.rows.pop(1)
    assert await sync() == (0, 0, 1, 1)
    world.session.expire_all()
    (row,) = await _rows(world)
    assert (row.confidence, row.properties_json) == (0.5, {})
    old.status = "deleting"
    await world.session.flush()
    gone = await service.sync_document(world.session, old.organization_id, old.id)
    assert gone.deleted == 1 and await _rows(world) == []


async def test_a_failed_write_keeps_the_session_and_is_partial(world: World) -> None:
    new, old = await world.doc(), await world.doc()
    builder = _Builder()
    builder.rows = [_relation(new, old)]
    builder.rows[0] = builder.rows[0].model_copy(update={"confidence": 3.0})
    result = await GraphRelationService([builder]).sync_document(
        world.session, new.organization_id, new.id
    )
    assert (result.status.value, result.failed_batches) == ("partial", 1)
    assert await _rows(world) == []


class _Copy:
    """A Neo4j store that is there, is down, or cannot be read."""

    def __init__(self, available: bool = True, readable: bool = True) -> None:
        self.available, self.readable = available, readable
        self.written: list[str] = []

    def is_available(self) -> bool:
        return self.available

    async def list_document_relations(self, **_: Any) -> list[Any] | None:
        return [] if self.readable else None

    async def get_relations(self, **_: Any) -> list[Any]:
        return []

    async def upsert_relations(self, *, relation_type: T, rows: Any, **_: Any) -> int:
        self.written += [relation_type.value] * len(rows)
        return len(rows)


@pytest.mark.parametrize(
    ("copy", "status"),
    [(_Copy(), "synced"), (_Copy(available=False), "partial"), (_Copy(readable=False), "partial")],
)
async def test_neo4j_gets_a_copy_and_its_absence_loses_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch, copy: _Copy, status: str
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(service_module, "DocumentRelationRepository", lambda: copy)
    new, old = await world.doc(), await world.doc()
    builder = _Builder()
    builder.rows = [_relation(new, old)]
    result = await GraphRelationService([builder]).sync_document(
        world.session, new.organization_id, new.id
    )
    assert (result.status.value, result.created) == (status, 1)
    assert len(await _rows(world)) == 1
    assert copy.written == (["VERSION_OF"] if status == "synced" else [])


async def test_an_injected_store_is_the_only_one(world: World) -> None:
    new, old = await world.doc(), await world.doc()
    builder, copy = _Builder(), _Copy()
    builder.rows = [_relation(new, old)]
    await GraphRelationService([builder], repository=copy).sync_document(  # type: ignore[arg-type]
        world.session, new.organization_id, new.id
    )
    assert copy.written == ["VERSION_OF"] and await _rows(world) == []


async def test_postgresql_looks_titles_up_in_the_text_index() -> None:
    statements: list[Any] = []

    class Session:
        def get_bind(self) -> Any:
            return SimpleNamespace(dialect=postgresql.dialect())

        async def execute(self, statement: Any) -> Any:
            statements.append(statement)
            return SimpleNamespace(scalars=lambda: [])

    found = await LinkKeyRepository().documents_that_write(
        Session(),  # type: ignore[arg-type]
        uuid4(),
        ["travel policy", "x plan"],
        exclude_id=uuid4(),
        limit=5,
    )
    sql = str(statements[0].compile(dialect=postgresql.dialect()))
    assert found == [] and sql.count("text_search_vector @@ phraseto_tsquery") == 2
    assert "documents.organization_id =" in sql


@pytest.mark.both_dialects
async def test_documents_that_write_a_title(db_session: AsyncSession) -> None:
    w = World(db_session)
    await w.org()
    await w.org()
    found, other, own = [await w.doc() for _ in range(3)]
    foreign = await w.doc(1)
    for document, text in (
        (found, "Costs follow the Travel Policy of May."),
        (other, "The policy on travel."),
        (own, "Travel Policy"),
        (foreign, "Travel Policy"),
    ):
        db_session.add(
            DocumentChunk(
                id=uuid4(),
                document_id=document.id,
                organization_id=document.organization_id,
                page_number=1,
                chunk_index=0,
                text=text,
                token_count=5,
                embedding_model="m",
                index_version="v1",
            )
        )
    await db_session.flush()
    writing = await LinkKeyRepository().documents_that_write(
        db_session, own.organization_id, ["travel policy"], exclude_id=own.id, limit=5
    )
    assert writing == [found.id]


# --- reads --------------------------------------------------------------------------------


async def test_related_documents_are_ranked_and_filtered(world: World) -> None:
    a, b, c, gone = [await world.doc() for _ in range(4)]
    await _add(
        world,
        _relation(a, b, T.REFERENCES, 0.9, anchor="B"),
        _relation(c, a, T.SUPERSEDES, 1.0),
        _relation(a, gone, T.REFERENCES, 1.0),
        _relation(b, c, T.REFERENCES, 0.1),
    )
    gone.status = "deleted"
    await world.session.flush()
    org = a.organization_id
    read = _reads(world).related_documents
    found = await read(organization_id=org, document_id=a.id)
    assert [(r.document_id, r.direction) for r in found] == [(str(c.id), "in"), (str(b.id), "out")]
    assert found[1].properties == {"anchor": "B"} and found[0].score > found[1].score
    assert len(await read(organization_id=org, document_id=a.id, limit=1)) == 1
    only = await read(organization_id=org, document_id=a.id, types=["REFERENCES"])
    assert [r.document_id for r in only] == [str(b.id)]
    # Weak relations stay out unless they are asked for.
    assert await read(organization_id=org, document_id=b.id, types=["REFERENCES"],
                      allowed_document_ids=[b.id, c.id]) == []  # fmt: skip
    weak = await read(organization_id=org, document_id=b.id, min_confidence=0.05,
                      allowed_document_ids=[b.id, c.id])  # fmt: skip
    assert [r.document_id for r in weak] == [str(c.id)]


@pytest.mark.isolation
async def test_reads_never_leave_the_organization_or_the_readable_set(world: World) -> None:
    a, hidden, far = [await world.doc() for _ in range(3)]
    foreign = await world.doc(1)
    org = a.organization_id
    await _add(world, _relation(a, hidden), _relation(hidden, far))
    # A row that should not exist: the other end belongs to another organization.
    await _add(world, _relation(a, foreign, T.REFERENCES))
    reads = _reads(world)
    everything = await reads.related_documents(organization_id=org, document_id=a.id)
    assert [r.document_id for r in everything] == [str(hidden.id)]
    allowed = [a.id, far.id, "not-an-id"]
    for organization, ids in ((org, allowed), (foreign.organization_id, None), (org, [far.id])):
        assert (
            await reads.related_documents(
                organization_id=organization, document_id=a.id, allowed_document_ids=ids
            )
            == []
        )
    # An unreadable document is not walked through either.
    path = {"from_document_id": a.id, "to_document_id": far.id}
    assert await reads.relation_path(organization_id=org, **path) is not None
    for ids in (allowed, [far.id]):
        assert (
            await reads.relation_path(organization_id=org, allowed_document_ids=ids, **path) is None
        )
    hood = await reads.neighbourhood(
        organization_id=org, document_ids=[a.id], depth=2, allowed_document_ids=allowed
    )
    assert hood.nodes == [] and hood.edges == [] and hood.seed_document_ids == [str(a.id)]


async def test_paths_and_neighbourhoods(world: World) -> None:
    a, b, c, d, lone = [await world.doc() for _ in range(5)]
    org = a.organization_id
    await _add(
        world, _relation(a, b), _relation(c, b, T.REFERENCES), _relation(c, d), _relation(d, a)
    )
    reads = _reads(world)
    path = await reads.relation_path(
        organization_id=org, from_document_id=a.id, to_document_id=c.id
    )
    assert path is not None and path.hops == 2
    assert path.document_ids[0] == str(a.id) and path.document_ids[-1] == str(c.id)
    for hops, end in ((1, c), (4, lone)):
        assert (
            await reads.relation_path(
                organization_id=org, from_document_id=a.id, to_document_id=end.id, max_hops=hops
            )
            is None
        )
    with pytest.raises(ValueError):
        await reads.relation_path(organization_id=org, from_document_id=a.id, to_document_id=a.id)
    near = await reads.neighbourhood(organization_id=org, document_ids=[a.id])
    assert {n.document_id for n in near.nodes} == {str(b.id), str(d.id)}
    wide = await reads.neighbourhood(organization_id=org, document_ids=[a.id], depth=2)
    assert {(n.document_id, n.hops) for n in wide.nodes} == {
        (str(b.id), 1),
        (str(d.id), 1),
        (str(c.id), 2),
    }
    assert len(wide.edges) == 4
    capped = await reads.neighbourhood(organization_id=org, document_ids=[a.id], depth=2, limit=1)
    assert len(capped.nodes) == 1 and len(capped.edges) == 1


async def test_a_failed_read_is_an_unreadable_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def broken() -> AsyncIterator[Any]:
        raise OSError("postgres://user:secret@db refused")
        yield  # pragma: no cover

    import app.db.session as session_module

    monkeypatch.setattr(session_module, "SessionLocal", broken)
    reads = queries_module.StoredRelationQueries()
    assert reads.is_available()
    with pytest.raises(GraphReadFailed) as caught:
        await reads.related_documents(organization_id=uuid4(), document_id=uuid4())
    assert "secret" not in str(caught.value)


async def test_the_read_service_answers_from_postgresql(world: World) -> None:
    a, b = await world.doc(), await world.doc()
    org = a.organization_id
    await _add(world, _relation(a, b))
    service = DocumentRelationReadService()
    assert service.is_available()
    session = world.session
    found = await service.related_documents(organization_id=org, document_id=a.id, session=session)
    many = await service.related_to_many(organization_id=org, document_ids=[a.id], session=session)
    assert [r.document_id for r in found] == [str(b.id)] == [
        r.document_id for r in many[str(a.id)]
    ]  # fmt: skip
    path = await service.relation_path(
        organization_id=org, from_document_id=a.id, to_document_id=b.id, session=session
    )
    hood = await service.neighbourhood(organization_id=org, document_ids=[a.id], session=session)
    assert path is not None and path.hops == 1 and len(hood.nodes) == 1


async def test_status_counts_the_stored_relations(world: World) -> None:
    org = world.orgs[0].id
    empty = await relation_status(world.session, org)
    assert (empty.graph_status, empty.relations_total) == ("ok", 0)
    assert empty.last_relation_change_at is None
    a, b, c = [await world.doc() for _ in range(3)]
    foreign = [await world.doc(1) for _ in range(2)]
    await _add(world, _relation(a, b), _relation(b, c), _relation(*foreign))
    status = await relation_status(world.session, org)
    assert status.relations_by_type == {"VERSION_OF": 2}
    assert status.last_relation_change_at is not None


# --- removal and repair ------------------------------------------------------------------


async def _key(world: World, document: Document) -> None:
    world.session.add(
        DocumentLinkKey(
            organization_id=document.organization_id,
            document_id=document.id,
            role="name",
            kind="title",
            key_hash="0" * 64,
        )
    )
    await world.session.flush()


async def test_a_deleted_document_leaves_no_relation_and_names_its_neighbours(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_vector(_document: Any) -> None:
        return None

    monkeypatch.setattr(deletion_graph, "remove_document_vector", no_vector)
    a, b, c = [await world.doc() for _ in range(3)]
    await _add(world, _relation(b, a), _relation(c, b), _relation(c, a, T.REFERENCES))
    await _key(world, b)

    @asynccontextmanager
    async def scope() -> AsyncIterator[AsyncSession]:
        yield world.session

    graph: dict[str, Any] = {"related_document_ids": [str(a.id), "x"]}

    async def clear(**_: Any) -> dict[str, Any]:
        return graph

    events: list[dict[str, Any]] = []
    deps = SimpleNamespace(
        SessionLocal=scope,
        graph_service=SimpleNamespace(clear_document_graph_facts=clear),
        log_document_event=lambda **kw: events.append(kw),
    )

    async def remove() -> set[UUID]:
        return set(
            await deletion_graph.remove_document_graph(
                deps, b, request_id=None, organization_id=str(b.organization_id), user_id="u"
            )
        )

    assert await remove() == {a.id, c.id}
    assert [row.relation_type for row in await _rows(world)] == ["REFERENCES"]
    assert await world.session.scalar(select(func.count()).select_from(DocumentLinkKey)) == 0
    # A Neo4j failure does not lose the neighbours PostgreSQL named.
    await _add(world, _relation(b, a))
    graph["document_graph_delete_failed"] = True
    assert await remove() == {a.id} and events[0]["error_type"] == "GraphDeleteFailed"


async def test_the_repair_task_fills_in_documents_without_relations(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    fresh = [await world.doc(created_at=base + timedelta(days=n)) for n in range(3)]
    done = await world.doc()
    await _key(world, done)
    await world.doc(status="deleted")
    failed = await world.doc(graph_relations_status="partial")
    await _key(world, failed)
    queued: list[tuple[str, list[UUID]]] = []

    async def request(_session: Any, ids: Any, *, reason: str) -> int:
        queued.append((reason, list(ids)))
        return len(ids)

    @asynccontextmanager
    async def maintenance() -> AsyncIterator[Any]:
        @asynccontextmanager
        async def begin() -> AsyncIterator[None]:
            yield

        yield SimpleNamespace(execute=world.session.execute, begin=begin)

    monkeypatch.setattr(tasks, "maintenance_session", maintenance)
    monkeypatch.setattr(tasks, "request_relation_sync", request)
    monkeypatch.setattr(settings, "graph_relations_event_max_documents", 2)
    assert await tasks._queue_failed_syncs() == 4
    assert queued == [
        ("repair", [failed.id]),
        ("catch_up", [fresh[2].id, fresh[1].id]),
        ("catch_up", [fresh[0].id]),
    ]
    queued.clear()
    monkeypatch.setattr(settings, "graph_references_enabled", False)
    assert await tasks._queue_failed_syncs() == 1
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    assert await tasks._queue_failed_syncs() == 0


async def test_a_database_error_in_a_write_is_reported(world: World) -> None:
    store = StoredRelationRepository(world.session)

    async def fail(_statement: Any) -> None:
        raise OperationalError("x", {}, Exception("secret"))

    broken = SimpleNamespace(begin_nested=world.session.begin_nested, execute=fail)
    store._session = broken  # type: ignore[assignment]
    assert (
        await store.delete_relations(
            organization_id=uuid4(), relation_type=T.VERSION_OF, relation_ids=[str(uuid4())]
        )
        == 0
    )
    assert await store.get_relations(relation_ids={}) == []
