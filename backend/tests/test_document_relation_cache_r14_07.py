"""Related-document read cache and per-document graph versions (R14-07).

Redis is ``FakeRedis``; Neo4j is ``QueryFakeGraph`` (reads) and, for the sync tests, the
same fake receiving the R14-02 writes. Covers hits, permission-fingerprint separation,
invalidation by a relation sync and by a document delete, and every fallback to the graph.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from graph_relation_query_fakes import QueryFakeGraph
from sqlalchemy.ext.asyncio import AsyncSession

import app.clients.neo4j_client as neo4j_module
from app.clients import redis_client as redis_module
from app.core import cache
from app.core.config import settings
from app.domains.graph.repositories import document_graph_versions as versions
from app.domains.graph.repositories.document_relation_queries import (
    DocumentRelationQueries,
    GraphReadFailed,
)
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.document_relation_read_service import (
    DocumentRelationReadService,
    permission_fingerprint,
)
from app.domains.graph.services.graph_relation_service import GraphRelationService
from app.models.document import Document
from app.models.organization import Organization
from app.models.user import User
from app.workers.ingestion import deletion_graph
from tests.redis_fakes import FakeClock, FakeRedis

ORG = "11111111-1111-1111-1111-111111111111"
T = DocumentRelationType


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRedis]:
    clock = FakeClock(1_800_000_000_000)
    redis = FakeRedis(clock=clock)
    monkeypatch.setattr(redis_module, "redis_client", redis)
    monkeypatch.setattr(settings, "redis_cache_url", None)
    monkeypatch.setattr(settings, "cache_enabled", True)
    monkeypatch.setattr(settings, "graph_relation_cache_ttl_seconds", 300)
    monkeypatch.setattr(cache, "now_ms", clock)
    yield redis


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> QueryFakeGraph:
    fake = QueryFakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    # These tests cover the reads from Neo4j; test_stored_relations_* cover PostgreSQL.
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(settings, "graph_write_batch_size", 50)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


class CountingQueries(DocumentRelationQueries):
    def __init__(self) -> None:
        self.loads = 0
        self.fail = False

    async def related_documents(self, **kwargs: Any) -> Any:
        self.loads += 1
        if self.fail:
            raise GraphReadFailed("related_documents")
        return await super().related_documents(**kwargs)


def _service() -> tuple[DocumentRelationReadService, CountingQueries]:
    queries = CountingQueries()
    return DocumentRelationReadService(queries), queries


def test_permission_fingerprint() -> None:
    assert permission_fingerprint(None) == "org"
    assert permission_fingerprint(["b", "a"]) == permission_fingerprint(["a", "b", "a"])
    assert permission_fingerprint(["a"]) != permission_fingerprint(["a", "b"])
    assert permission_fingerprint([]) != "org"


async def test_second_read_is_a_cache_hit(fake_redis: FakeRedis, graph: QueryFakeGraph) -> None:
    graph.add_relation("SUPERSEDES", ORG, "a", "b")
    service, queries = _service()

    first = await service.related_documents(organization_id=ORG, document_id="a")
    second = await service.related_documents(organization_id=ORG, document_id="a")

    assert [r.document_id for r in first] == ["b"] and second == first
    assert queries.loads == 1
    keys = [k for k in fake_redis.keyspace.strings if ":graph_related_documents:" in k]
    assert len(keys) == 1 and f":org:{ORG}:" in keys[0] and ":a:" in keys[0]


@pytest.mark.isolation
async def test_callers_with_different_permissions_never_share_a_value(
    fake_redis: FakeRedis, graph: QueryFakeGraph
) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "secret")
    graph.add_relation("REFERENCES", ORG, "a", "b")
    service, queries = _service()

    wide = await service.related_documents(organization_id=ORG, document_id="a")
    narrow = await service.related_documents(
        organization_id=ORG, document_id="a", allowed_document_ids=["a", "b"]
    )

    assert {r.document_id for r in wide} == {"b", "secret"}
    assert [r.document_id for r in narrow] == ["b"]
    assert queries.loads == 2


async def test_a_relation_sync_bump_invalidates(
    fake_redis: FakeRedis, graph: QueryFakeGraph
) -> None:
    graph.add_relation("SUPERSEDES", ORG, "a", "b")
    service, queries = _service()
    await service.related_documents(organization_id=ORG, document_id="a")

    graph.add_relation("REFERENCES", ORG, "c", "a")
    assert await versions.bump_document_graph_versions(ORG, ["a", "a", ""]) == 1
    rows = await service.related_documents(organization_id=ORG, document_id="a")

    assert {r.document_id for r in rows} == {"b", "c"} and queries.loads == 2


async def test_failures_are_never_cached(fake_redis: FakeRedis, graph: QueryFakeGraph) -> None:
    graph.add_relation("SUPERSEDES", ORG, "a", "b")
    service, queries = _service()
    queries.fail = True
    with pytest.raises(GraphReadFailed):
        await service.related_documents(organization_id=ORG, document_id="a")
    queries.fail = False
    assert len(await service.related_documents(organization_id=ORG, document_id="a")) == 1
    assert queries.loads == 2


async def test_fallbacks_read_the_graph(
    fake_redis: FakeRedis, graph: QueryFakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph.add_relation("SUPERSEDES", ORG, "a", "b")
    service, queries = _service()

    monkeypatch.setattr(settings, "graph_relation_cache_ttl_seconds", 0)
    await service.related_documents(organization_id=ORG, document_id="a")
    await service.related_documents(organization_id=ORG, document_id="a")
    assert queries.loads == 2

    monkeypatch.setattr(settings, "graph_relation_cache_ttl_seconds", 300)

    async def broken_get(key: str) -> str | None:
        raise ConnectionError("redis://secret-host down")

    monkeypatch.setattr(fake_redis, "get", broken_get)
    await service.related_documents(organization_id=ORG, document_id="a")
    assert queries.loads == 3  # version unreadable: no cache

    monkeypatch.setattr(redis_module, "redis_client", None)
    await service.related_documents(organization_id=ORG, document_id="a")
    assert queries.loads == 4


async def test_graph_off_reads_nothing(
    fake_redis: FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    service, queries = _service()
    assert await service.related_documents(organization_id=ORG, document_id="a") == []
    assert queries.loads == 0
    with pytest.raises(ValueError):
        await service.related_documents(organization_id=ORG, document_id="a", types=["NOPE"])


async def test_path_and_neighbourhood_pass_the_permission_filter(graph: QueryFakeGraph) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "secret")
    graph.add_relation("REFERENCES", ORG, "secret", "b")
    graph.add_relation("REFERENCES", ORG, "a", "c")
    service = DocumentRelationReadService()

    assert (
        await service.relation_path(
            organization_id=ORG,
            from_document_id="a",
            to_document_id="b",
            allowed_document_ids=["a", "b", "c"],
        )
        is None
    )
    path = await service.relation_path(
        organization_id=ORG, from_document_id="a", to_document_id="b"
    )
    assert path is not None and path.document_ids == ["a", "secret", "b"]
    hood = await service.neighbourhood(
        organization_id=ORG, document_ids=["a"], depth=2, allowed_document_ids=["a", "b", "c"]
    )
    assert [n.document_id for n in hood.nodes] == ["c"]


# --- graph versions ------------------------------------------------------------


async def test_version_is_none_without_redis_or_with_the_cache_off(
    monkeypatch: pytest.MonkeyPatch, fake_redis: FakeRedis
) -> None:
    first = await versions.document_graph_version(ORG, "a")
    assert first == await versions.document_graph_version(ORG, "a")
    await versions.bump_document_graph_versions(ORG, ["a"])
    assert await versions.document_graph_version(ORG, "a") == (first or 0) + 1

    monkeypatch.setattr(settings, "cache_enabled", False)
    assert await versions.document_graph_version(ORG, "a") is None
    monkeypatch.setattr(settings, "cache_enabled", True)
    monkeypatch.setattr(redis_module, "redis_client", None)
    assert await versions.document_graph_version(ORG, "a") is None
    assert await versions.bump_document_graph_versions(ORG, ["a"]) == 0
    assert await versions.bump_document_graph_versions(ORG, []) == 0


async def test_version_keys_expire_and_bumps_refresh_the_expiry(fake_redis: FakeRedis) -> None:
    ttl_ms = versions.VERSION_TTL_SECONDS * 1000
    assert versions.VERSION_TTL_SECONDS > 86_400  # above the largest cache TTL
    read_key = cache.version_key(versions.VERSION_KIND, f"{ORG}:read-only")
    bumped_key = cache.version_key(versions.VERSION_KIND, f"{ORG}:deleted")

    await versions.document_graph_version(ORG, "read-only")
    await versions.bump_document_graph_versions(ORG, ["deleted"])
    assert fake_redis.keyspace.pttl(read_key) == ttl_ms
    assert fake_redis.keyspace.pttl(bumped_key) == ttl_ms

    clock = fake_redis.clock
    assert isinstance(clock, FakeClock)
    clock.advance(ttl_ms // 2)
    await versions.bump_document_graph_versions(ORG, ["deleted"])
    assert fake_redis.keyspace.pttl(bumped_key) == ttl_ms
    clock.advance(ttl_ms)
    assert not fake_redis.keyspace.exists(read_key)
    assert not fake_redis.keyspace.exists(bumped_key)


async def test_version_read_racing_a_concurrent_initialisation(
    monkeypatch: pytest.MonkeyPatch, fake_redis: FakeRedis
) -> None:
    async def lost_race(key: str, value: Any, **_: Any) -> None:
        return None

    monkeypatch.setattr(fake_redis, "set", lost_race)
    # The winner's value is read back; if it vanished meanwhile, our clock value is used.
    assert await versions.document_graph_version(ORG, "a") == fake_redis.clock()

    calls = 0

    async def get_after_race(key: str) -> str | None:
        nonlocal calls
        calls += 1
        return None if calls == 1 else "42"

    monkeypatch.setattr(fake_redis, "get", get_after_race)
    assert await versions.document_graph_version(ORG, "b") == 42


async def test_failed_bump_is_counted_not_raised(
    monkeypatch: pytest.MonkeyPatch, fake_redis: FakeRedis
) -> None:
    async def broken_incr(key: str) -> int:
        raise ConnectionError("redis://secret-host down")

    monkeypatch.setattr(fake_redis, "incr", broken_incr)
    assert await versions.bump_document_graph_versions(ORG, ["a", "b"]) == 0


# --- invalidation by relation sync and by delete ----------------------------------


@dataclass
class Builder:
    relation_types: tuple[DocumentRelationType, ...]
    name: str = "test"
    rows: dict[str, list[DocumentRelation]] = field(default_factory=dict)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        return self.rows.get(str(document.id), [])


async def _seed(session: AsyncSession) -> tuple[UUID, list[UUID]]:
    suffix = uuid4().hex[:10]
    org = Organization(name=f"Cache {suffix}", slug=f"cache-{suffix}")
    session.add(org)
    await session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"cache-{suffix}",
        email=f"cache-{suffix}@example.com",
    )
    session.add(user)
    await session.flush()
    ids = []
    for i in range(3):
        doc = Document(
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename=f"doc-{i}.txt",
            file_type="txt",
            storage_bucket="documents",
            storage_object_key=f"uploads/{org.id}/{uuid4()}.txt",
            status="indexed",
        )
        session.add(doc)
        await session.flush()
        ids.append(doc.id)
    await session.commit()
    return org.id, ids


def _rel(org: UUID, t: DocumentRelationType, a: UUID, b: UUID) -> DocumentRelation:
    return DocumentRelation(
        organization_id=str(org),
        relation_type=t,
        from_id=str(a),
        to_id=str(b),
        source=RelationSource.METADATA,
    )


async def test_sync_bumps_both_ends_of_changed_relations_only(
    db_session: AsyncSession, fake_redis: FakeRedis, graph: QueryFakeGraph
) -> None:
    org, (d1, d2, d3) = await _seed(db_session)
    builder = Builder((T.SUPERSEDES,), rows={str(d1): [_rel(org, T.SUPERSEDES, d2, d1)]})
    service = GraphRelationService([builder])
    reads = DocumentRelationReadService()

    before = await versions.document_graph_version(org, d2)
    assert await reads.related_documents(organization_id=org, document_id=d2) == []
    await service.sync_document(db_session, org, d1)
    after = await versions.document_graph_version(org, d2)
    assert after != before
    rows = await reads.related_documents(organization_id=org, document_id=d2)
    assert [r.document_id for r in rows] == [str(d1)]

    # A retry writes nothing, so nothing is bumped.
    await service.sync_document(db_session, org, d1)
    assert await versions.document_graph_version(org, d2) == after

    # The relation goes away: the other end (d2) is bumped through the stored endpoint.
    builder.rows[str(d1)] = [_rel(org, T.SUPERSEDES, d3, d1)]
    await service.sync_document(db_session, org, d1)
    assert await versions.document_graph_version(org, d2) != after
    assert await reads.related_documents(organization_id=org, document_id=d2) == []


async def test_document_delete_bumps_the_document_and_its_neighbours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bumped: list[tuple[Any, list[Any]]] = []

    async def record(org: Any, ids: Any) -> int:
        bumped.append((org, list(ids)))
        return len(bumped)

    async def noop(document: Any) -> None:
        return None

    monkeypatch.setattr(deletion_graph, "bump_document_graph_versions", record)
    monkeypatch.setattr(deletion_graph, "remove_document_vector", noop)
    org, doc, related = uuid4(), uuid4(), uuid4()

    class Graph:
        async def clear_document_graph_facts(self, **_: Any) -> Any:
            return {"related_document_ids": [str(related)]}

    deps = SimpleNamespace(graph_service=Graph(), log_document_event=lambda **_: None)
    document = SimpleNamespace(id=doc, organization_id=org)
    out = await deletion_graph.remove_document_graph(
        deps, document, request_id=None, organization_id=str(org), user_id="u"
    )
    assert out == [related]
    assert bumped == [(org, [doc, related])]
