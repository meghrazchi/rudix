"""SHARES_ENTITY builder, repair task and delete hook (R14-06)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from graph_vector_fakes import FakeQdrant
from qdrant_client.http.exceptions import UnexpectedResponse
from sqlalchemy.ext.asyncio import AsyncSession
from test_graph_relation_builders_r14_03 import World

import app.clients.neo4j_client as neo4j_module
from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.graph.repositories import document_entity_overlap_repository as overlap
from app.domains.graph.repositories.document_entity_overlap_repository import (
    DocumentEntityOverlapRepository,
    SharedEntities,
)
from app.domains.graph.repositories.document_vector_repository import (
    DocumentVectorRepository,
    MeanVector,
)
from app.domains.graph.schemas.document_relations import DocumentRelationType, RelationSource
from app.domains.graph.services.relation_builders import SharesEntityBuilder
from app.workers import graph_relation_tasks as tasks
from app.workers.ingestion import deletion_graph


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    w = World(db_session)
    await w.org()
    await w.org()
    return w


class FakeOverlap:
    def __init__(self, result: list[SharedEntities] | None) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def shared_entities(self, **kwargs: Any) -> list[SharedEntities] | None:
        self.calls.append(kwargs)
        return self.result


async def test_shares_entity_relations_properties_and_scope(world: World) -> None:
    a, b, gone = await world.doc(), await world.doc(), await world.doc(status="deleting")
    foreign = await world.doc(1)
    fake = FakeOverlap(
        [
            SharedEntities(str(b.id), 4, ["e1", "e2"]),
            SharedEntities(str(gone.id), 3, ["e1"]),
            SharedEntities(str(foreign.id), 9, ["e1"]),
            SharedEntities(str(uuid4()), 3, ["e1"]),
            SharedEntities("not-a-uuid", 3, ["e1"]),
            SharedEntities(str(a.id), 3, ["e1"]),
        ]
    )
    rows = list(await SharesEntityBuilder(fake).build(world.session, a))  # type: ignore[arg-type]
    assert len(rows) == 1
    relation = rows[0]
    assert relation.relation_type == DocumentRelationType.SHARES_ENTITY
    assert relation.source == RelationSource.METADATA
    assert {relation.from_id, relation.to_id} == {str(a.id), str(b.id)}
    assert relation.properties == {"entity_count": 4, "top_entity_ids": ["e1", "e2"]}
    call = fake.calls[0]
    assert call["organization_id"] == a.organization_id
    assert call["min_entities"] == settings.graph_shares_entity_min_entities
    assert call["limit"] == settings.graph_shares_entity_max_per_document * 2


async def test_shares_entity_cap_and_empty(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "graph_shares_entity_max_per_document", 1)
    a, b, c = await world.doc(), await world.doc(), await world.doc()
    fake = FakeOverlap([SharedEntities(str(b.id), 5, ["e"]), SharedEntities(str(c.id), 4, ["e"])])
    rows = await SharesEntityBuilder(fake).build(world.session, a)  # type: ignore[arg-type]
    assert len(rows) == 1 and str(b.id) in {rows[0].from_id, rows[0].to_id}
    assert await SharesEntityBuilder(FakeOverlap([])).build(world.session, a) == []  # type: ignore[arg-type]
    assert (
        await SharesEntityBuilder(FakeOverlap([SharedEntities("x", 3, [])])).build(  # type: ignore[arg-type]
            world.session, a
        )
        == []
    )


class MappedOverlap:
    def __init__(self, by_doc: dict[Any, list[SharedEntities] | None]) -> None:
        self.by_doc = by_doc

    async def shared_entities(self, **kwargs: Any) -> list[SharedEntities] | None:
        return self.by_doc[kwargs["document_id"]]


async def test_shares_entity_past_cap_kept_only_when_mutual(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_shares_entity_max_per_document", 1)
    a, b, c, d = await world.doc(), await world.doc(), await world.doc(), await world.doc()
    fake = MappedOverlap(
        {
            a.id: [SharedEntities(str(x.id), 5, ["e"]) for x in (b, c, d)],
            c.id: [SharedEntities(str(a.id), 4, ["e"])],
            d.id: [SharedEntities(str(b.id), 9, ["e"])],
        }
    )
    rows = await SharesEntityBuilder(fake).build(world.session, a)  # type: ignore[arg-type]
    others = {r.to_id if r.from_id == str(a.id) else r.from_id for r in rows}
    assert others == {str(b.id), str(c.id)}


async def test_shares_entity_mutual_failed_read_raises(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_shares_entity_max_per_document", 1)
    a, b, c = await world.doc(), await world.doc(), await world.doc()
    fake = MappedOverlap(
        {
            a.id: [SharedEntities(str(b.id), 5, ["e"]), SharedEntities(str(c.id), 4, ["e"])],
            c.id: None,
        }
    )
    with pytest.raises(RuntimeError):
        await SharesEntityBuilder(fake).build(world.session, a)  # type: ignore[arg-type]


async def test_shares_entity_failed_read_raises_so_edges_are_kept(world: World) -> None:
    a = await world.doc()
    with pytest.raises(RuntimeError):
        await SharesEntityBuilder(FakeOverlap(None)).build(world.session, a)  # type: ignore[arg-type]


# --- overlap repository ----------------------------------------------------------------


class FakeResult:
    def __init__(self, records: list[dict[str, Any]]) -> None:
        self.records = records

    async def data(self) -> list[dict[str, Any]]:
        return self.records


class FakeNeoSession:
    def __init__(self, parent: FakeNeo) -> None:
        self.parent = parent

    async def __aenter__(self) -> FakeNeoSession:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def run(self, query: Any, **params: Any) -> FakeResult:
        self.parent.runs.append((str(query.text), params))
        if self.parent.fail:
            raise RuntimeError("secret detail")
        return FakeResult(self.parent.records)


class FakeNeo:
    def __init__(self, records: list[dict[str, Any]], fail: bool = False) -> None:
        self.records, self.fail = records, fail
        self.runs: list[tuple[str, dict[str, Any]]] = []

    def session(self, **_: Any) -> FakeNeoSession:
        return FakeNeoSession(self)


async def test_overlap_repository_binds_organization_and_maps_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = FakeNeo([{"document_id": "d1", "entity_count": 3, "top_entity_ids": ["e1", "e2"]}])
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    org, doc = uuid4(), uuid4()
    found = await DocumentEntityOverlapRepository().shared_entities(
        organization_id=org, document_id=doc, min_entities=3, top_entities=2, limit=10
    )
    assert found == [SharedEntities("d1", 3, ["e1", "e2"])]
    cypher, params = fake.runs[0]
    assert params["organization_id"] == str(org) and params["document_id"] == str(doc)
    assert cypher.count("organization_id: $organization_id") == 3
    assert "$organization_id" in overlap.SHARED_ENTITIES_CYPHER


async def test_overlap_repository_failure_and_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = DocumentEntityOverlapRepository()
    args: dict[str, Any] = {
        "organization_id": uuid4(),
        "document_id": uuid4(),
        "min_entities": 3,
        "top_entities": 2,
        "limit": 10,
    }
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    assert await repo.shared_entities(**args) == []
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", FakeNeo([], fail=True))
    assert await repo.shared_entities(**args) is None


# --- delete hook -----------------------------------------------------------------------


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> FakeQdrant:
    fake = FakeQdrant()
    monkeypatch.setattr(qdrant_module, "qdrant_client", fake)
    monkeypatch.setattr(settings, "qdrant_vector_size", 4)
    monkeypatch.setattr(settings, "qdrant_collection_alias", None)
    return fake


async def test_delete_removes_only_this_documents_vector(
    world: World, qdrant: FakeQdrant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "graph_similarity_enabled", True)
    a, b = await world.doc(), await world.doc()
    repo = DocumentVectorRepository()
    mean = MeanVector([1.0, 0.0, 0.0, 0.0], "h", 1, 0)
    for d in (a, b):
        await repo.upsert(organization_id=d.organization_id, document_id=d.id, mean=mean)
    await deletion_graph.remove_document_vector(a)
    assert await repo.get_stored(organization_id=a.organization_id, document_id=a.id) is None
    assert await repo.get_stored(organization_id=b.organization_id, document_id=b.id) is not None


async def test_delete_hook_runs_without_flags_and_swallows_failures(
    world: World, qdrant: FakeQdrant, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = await world.doc()
    calls: list[Any] = []

    async def fake_delete(self: Any, **kw: Any) -> bool:
        calls.append(kw)
        raise RuntimeError("down")

    monkeypatch.setattr(DocumentVectorRepository, "delete", fake_delete)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(settings, "graph_similarity_enabled", False)
    await deletion_graph.remove_document_vector(a)
    assert len(calls) == 1


async def test_upsert_recreates_a_collection_dropped_outside_the_worker(
    qdrant: FakeQdrant,
) -> None:
    from graph_vector_fakes import not_found

    repo = DocumentVectorRepository()
    mean = MeanVector([1.0, 0.0, 0.0, 0.0], "h", 1, 0)
    org, doc = uuid4(), uuid4()
    await repo.upsert(organization_id=org, document_id=doc, mean=mean)
    qdrant.collections.clear()
    original = qdrant.upsert
    state = {"failed": False}

    def flaky(**kw: Any) -> None:
        if not state["failed"]:
            state["failed"] = True
            raise not_found()
        original(**kw)

    qdrant.upsert = flaky  # type: ignore[method-assign]
    await repo.upsert(organization_id=org, document_id=doc, mean=mean)
    assert await repo.get_stored(organization_id=org, document_id=doc) is not None


async def test_upsert_other_errors_propagate(qdrant: FakeQdrant) -> None:
    repo = DocumentVectorRepository()
    mean = MeanVector([1.0, 0.0, 0.0, 0.0], "h", 1, 0)

    def boom(**_: Any) -> None:
        raise UnexpectedResponse(500, "x", b"", None)  # type: ignore[arg-type]

    qdrant.upsert = boom  # type: ignore[method-assign]
    with pytest.raises(UnexpectedResponse):
        await repo.upsert(organization_id=uuid4(), document_id=uuid4(), mean=mean)


# --- repair task -----------------------------------------------------------------------


async def test_repair_queues_failed_and_partial_documents(
    world: World, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = await world.doc(graph_relations_status="failed")
    partial = await world.doc(graph_relations_status="partial")
    await world.doc(graph_relations_status="completed")
    await world.doc(graph_relations_status="failed", status="deleted")
    queued: list[Any] = []

    class FakeMaintenance:
        async def __aenter__(self) -> AsyncSession:
            return db_session

        async def __aexit__(self, *_: Any) -> None:
            return None

    async def fake_request(session: Any, ids: Any, *, reason: str) -> int:
        queued.append((set(ids), reason))
        return len(queued[-1][0])

    monkeypatch.setattr(tasks, "maintenance_session", lambda: FakeMaintenance())
    monkeypatch.setattr(tasks, "request_relation_sync", fake_request)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "graph_similarity_repair_batch_size", 10)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    assert await tasks._queue_failed_syncs() == 0
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    # The session is shared with the test transaction, so ``begin()`` is not repeated.
    monkeypatch.setattr(db_session, "begin", lambda: _NoTransaction(), raising=False)
    assert await tasks._queue_failed_syncs() == 2
    assert queued[0][0] == {failed.id, partial.id} and queued[0][1] == "repair"


async def test_repair_respects_batch_limit_and_oldest_first(
    world: World, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    base = datetime(2026, 1, 1, tzinfo=UTC)
    docs = [
        await world.doc(graph_relations_status="failed", updated_at=base + timedelta(hours=h))
        for h in (3, 1, 2, 0)
    ]
    queued: list[Any] = []

    class FakeMaintenance:
        async def __aenter__(self) -> AsyncSession:
            return db_session

        async def __aexit__(self, *_: Any) -> None:
            return None

    async def fake_request(session: Any, ids: Any, *, reason: str) -> int:
        queued.append(set(ids))
        return len(queued[-1])

    monkeypatch.setattr(tasks, "maintenance_session", lambda: FakeMaintenance())
    monkeypatch.setattr(tasks, "request_relation_sync", fake_request)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "graph_similarity_repair_batch_size", 2)
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(db_session, "begin", lambda: _NoTransaction(), raising=False)
    assert await tasks._queue_failed_syncs() == 2
    assert queued[0] == {docs[3].id, docs[1].id}


class _NoTransaction:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_: Any) -> None:
        return None


def test_repair_task_wrapper_and_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake() -> int:
        return 7

    monkeypatch.setattr(tasks, "_queue_failed_syncs", fake)
    assert tasks.repair_document_relations_task.run() == {"queued": 7}
    from app.workers.celery_app import BEAT_SCHEDULE, TASK_ROUTES

    entry = BEAT_SCHEDULE["documents-graph-relations-repair"]
    assert entry["task"] == tasks.REPAIR_TASK_NAME in TASK_ROUTES
