"""Similarity relations (R14-06): document vectors, neighbour selection, refresh, isolation."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from graph_vector_fakes import FakeQdrant, not_found
from sqlalchemy.ext.asyncio import AsyncSession
from test_graph_relation_builders_r14_03 import World

from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.graph.repositories import document_vector_repository as dvr
from app.domains.graph.repositories.document_vector_repository import (
    DocumentVectorRepository,
    MeanVector,
    hash_vector,
    mean_of,
    point_id,
)
from app.domains.graph.schemas.document_relations import DocumentRelationType, RelationSource
from app.domains.graph.services import relation_builders
from app.domains.graph.services.relation_builders import SimilarBuilder
from app.models.document import Document

CHUNKS = "chunks_test"
SIZE = 4


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    w = World(db_session)
    await w.org()
    await w.org()
    return w


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> FakeQdrant:
    fake = FakeQdrant()
    monkeypatch.setattr(qdrant_module, "qdrant_client", fake)
    monkeypatch.setattr(settings, "qdrant_collection", CHUNKS)
    monkeypatch.setattr(settings, "qdrant_vector_size", SIZE)
    monkeypatch.setattr(settings, "qdrant_collection_alias", None)
    monkeypatch.setattr(settings, "document_index_version", "v1")
    monkeypatch.setattr(settings, "graph_similar_min_score", 0.9)
    monkeypatch.setattr(settings, "graph_similar_top_k", 2)
    monkeypatch.setattr(settings, "graph_similar_candidate_factor", 3)
    monkeypatch.setattr(settings, "graph_similarity_enabled", True)
    dvr.reset_ensured_cache()
    return fake


@pytest.fixture
def refreshed(monkeypatch: pytest.MonkeyPatch) -> list[list[UUID]]:
    calls: list[list[UUID]] = []

    async def fake_request(session: Any, ids: Any, *, reason: str) -> int:
        assert reason == "similarity_changed"
        calls.append(list(ids))
        return len(calls[-1])

    from app.domains.graph.services.relation_builders import similar

    monkeypatch.setattr(similar, "request_relation_sync", fake_request)
    return calls


def put_chunks(
    qdrant: FakeQdrant,
    document: Document,
    vectors: list[list[float]],
    *,
    organization_id: UUID | None = None,
    index_version: str = "v1",
) -> None:
    org = str(organization_id or document.organization_id)
    for vector in vectors:
        qdrant.add_chunk(
            CHUNKS,
            str(uuid4()),
            vector,
            {
                "organization_id": org,
                "document_id": str(document.id),
                "index_version": index_version,
            },
        )


def drop_chunks(qdrant: FakeQdrant, document: Document) -> None:
    qdrant.collections[CHUNKS] = {
        pid: p
        for pid, p in qdrant.collections[CHUNKS].items()
        if p["payload"]["document_id"] != str(document.id)
    }


def angle(x: float) -> list[float]:
    """A unit-ish vector; the smaller the difference of ``x``, the more similar."""
    return [1.0, x, 0.0, 0.0]


async def build(world: World, document: Document) -> list[Any]:
    return list(await SimilarBuilder().build(world.session, document))


def targets(document: Document, relations: list[Any]) -> set[str]:
    me = str(document.id)
    return {r.to_id if r.from_id == me else r.from_id for r in relations}


# --- helpers ---------------------------------------------------------------------------


def test_mean_is_normalised_and_skips_wrong_sizes() -> None:
    mean = mean_of([[3.0, 0.0], [3.0, 0.0], [1.0, 2.0, 3.0]], 2)
    assert mean == pytest.approx([1.0, 0.0])
    assert mean_of([[1.0]], 2) is None
    assert mean_of([[1.0, 0.0], [-1.0, 0.0]], 2) is None
    assert hash_vector([0.1, 0.2]) == hash_vector([0.1, 0.2]) != hash_vector([0.1, 0.3])


def test_point_id_is_stable_per_organization_and_document() -> None:
    a, b, d = uuid4(), uuid4(), uuid4()
    assert point_id(a, d) == point_id(a, d) != point_id(b, d)


def test_collection_name_carries_the_size_only_when_it_differs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "qdrant_vector_size", 8)
    repo = DocumentVectorRepository()
    assert repo.collection_for(8) == settings.graph_document_vectors_collection
    assert repo.collection_for(16) == f"{settings.graph_document_vectors_collection}_16"


# --- repository ------------------------------------------------------------------------


async def test_mean_vector_uses_only_own_org_and_index_version(
    world: World, qdrant: FakeQdrant
) -> None:
    doc = await world.doc()
    put_chunks(qdrant, doc, [[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]])
    put_chunks(qdrant, doc, [[0.0, 9.0, 0.0, 0.0]], index_version="old")
    # A point of the same document id under another organization is never read.
    put_chunks(qdrant, doc, [[0.0, 0.0, 9.0, 0.0]], organization_id=world.orgs[1].id)
    qdrant.add_chunk(CHUNKS, "bad", [1.0], {"organization_id": str(doc.organization_id)})
    repo = DocumentVectorRepository()
    mean = await repo.mean_vector(organization_id=doc.organization_id, document_id=doc.id)
    assert mean is not None
    assert mean.values == pytest.approx([1.0, 0.0, 0.0, 0.0])
    assert mean.chunk_count == 2
    assert mean.generation == 0
    own_filters = [s["filter"] for s in qdrant.searches if s["op"] == "scroll"]
    assert all(f.must[0].match.value == str(doc.organization_id) for f in own_filters)


async def test_mean_vector_pages_and_caps_chunks(
    world: World, qdrant: FakeQdrant, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = await world.doc()
    put_chunks(qdrant, doc, [angle(i / 10) for i in range(5)])
    monkeypatch.setattr(dvr, "_SCROLL_PAGE", 2)
    repo = DocumentVectorRepository()
    full = await repo.mean_vector(organization_id=doc.organization_id, document_id=doc.id)
    assert full is not None and full.chunk_count == 5
    monkeypatch.setattr(settings, "graph_similar_max_chunks", 3)
    capped = await repo.mean_vector(organization_id=doc.organization_id, document_id=doc.id)
    assert capped is not None and capped.chunk_count == 3


async def test_mean_vector_none_without_vectors(world: World, qdrant: FakeQdrant) -> None:
    doc = await world.doc()
    qdrant.collections[CHUNKS] = {}
    repo = DocumentVectorRepository()
    assert await repo.mean_vector(organization_id=doc.organization_id, document_id=doc.id) is None


async def test_upsert_creates_collection_once_and_get_stored_round_trips(
    world: World, qdrant: FakeQdrant
) -> None:
    doc = await world.doc()
    repo = DocumentVectorRepository()
    org = doc.organization_id
    assert await repo.get_stored(organization_id=org, document_id=doc.id) is None
    mean = MeanVector([1.0, 0.0, 0.0, 0.0], "h1", 3, 7)
    await repo.upsert(organization_id=org, document_id=doc.id, mean=mean)
    await repo.upsert(organization_id=org, document_id=doc.id, mean=mean)
    assert qdrant.created == [f"{settings.graph_document_vectors_collection}:{SIZE}"]
    stored = await repo.get_stored(organization_id=org, document_id=doc.id)
    assert stored is not None and stored.vector_hash == "h1" and stored.generation == 7
    # Another organization cannot read the point through the same document id.
    assert await repo.get_stored(organization_id=world.orgs[1].id, document_id=doc.id) is None


async def test_get_stored_ignores_a_point_of_another_organization(
    world: World, qdrant: FakeQdrant
) -> None:
    doc = await world.doc()
    repo = DocumentVectorRepository()
    name = repo.collection_for(SIZE)
    qdrant.add_chunk(
        name,
        point_id(doc.organization_id, doc.id),
        [1.0, 0.0, 0.0, 0.0],
        {"organization_id": str(world.orgs[1].id), "document_id": str(doc.id)},
    )
    assert await repo.get_stored(organization_id=doc.organization_id, document_id=doc.id) is None


async def test_get_stored_without_generation_payload(world: World, qdrant: FakeQdrant) -> None:
    doc = await world.doc()
    repo = DocumentVectorRepository()
    qdrant.add_chunk(
        repo.collection_for(SIZE),
        point_id(doc.organization_id, doc.id),
        [1.0, 0.0, 0.0, 0.0],
        {"organization_id": str(doc.organization_id)},
    )
    stored = await repo.get_stored(organization_id=doc.organization_id, document_id=doc.id)
    assert stored is not None and stored.generation is None and stored.vector_hash is None


async def test_delete_is_organization_scoped_and_tolerates_missing_collection(
    world: World, qdrant: FakeQdrant
) -> None:
    a = await world.doc(0)
    repo = DocumentVectorRepository()
    assert await repo.delete(organization_id=a.organization_id, document_id=a.id) is False
    mean = MeanVector([1.0, 0.0, 0.0, 0.0], "h", 1, 0)
    await repo.upsert(organization_id=a.organization_id, document_id=a.id, mean=mean)
    # The other organization's delete for the same document id removes nothing.
    await repo.delete(organization_id=world.orgs[1].id, document_id=a.id)
    assert await repo.get_stored(organization_id=a.organization_id, document_id=a.id) is not None
    assert await repo.delete(organization_id=a.organization_id, document_id=a.id) is True
    assert await repo.get_stored(organization_id=a.organization_id, document_id=a.id) is None


async def test_neighbours_missing_collection_and_non_404_errors(
    world: World, qdrant: FakeQdrant, monkeypatch: pytest.MonkeyPatch
) -> None:
    doc = await world.doc()
    repo = DocumentVectorRepository()
    org = doc.organization_id
    assert (
        await repo.neighbours(organization_id=org, document_id=doc.id, limit=3, min_score=0.5) == []
    )
    assert await repo.neighbours_of_many(
        organization_id=org, document_ids=[doc.id], limit=3, min_score=0.5
    ) == [[]]
    assert (
        await repo.neighbours_of_many(organization_id=org, document_ids=[], limit=3, min_score=0.5)
        == []
    )

    from qdrant_client.http.exceptions import UnexpectedResponse

    def boom(**_: Any) -> Any:
        raise UnexpectedResponse(500, "err", b"", None)  # type: ignore[arg-type]

    for name in ("retrieve", "query_points", "query_batch_points", "delete"):
        monkeypatch.setattr(qdrant, name, boom)
    with pytest.raises(UnexpectedResponse):
        await repo.get_stored(organization_id=org, document_id=doc.id)
    with pytest.raises(UnexpectedResponse):
        await repo.neighbours(organization_id=org, document_id=doc.id, limit=1, min_score=0.1)
    with pytest.raises(UnexpectedResponse):
        await repo.neighbours_of_many(
            organization_id=org, document_ids=[doc.id], limit=1, min_score=0.1
        )
    with pytest.raises(UnexpectedResponse):
        await repo.delete(organization_id=org, document_id=doc.id)
    assert not_found().status_code == 404


async def test_hits_drop_foreign_malformed_and_self(world: World, qdrant: FakeQdrant) -> None:
    from types import SimpleNamespace as P

    org, me, other = world.orgs[0].id, uuid4(), uuid4()
    points = [
        P(payload={"organization_id": str(org), "document_id": str(other)}, score=0.9),
        P(
            payload={"organization_id": str(world.orgs[1].id), "document_id": str(uuid4())},
            score=0.9,
        ),
        P(payload={"organization_id": str(org), "document_id": "not-a-uuid"}, score=0.9),
        P(payload={"organization_id": str(org)}, score=0.9),
        P(payload={"organization_id": str(org), "document_id": str(me)}, score=0.9),
        P(payload=None, score=0.9),
    ]
    hits = DocumentVectorRepository._hits(org, me, points)
    assert [h.document_id for h in hits] == [other]
    assert DocumentVectorRepository._hits(org, me, None) == []


# --- builder ---------------------------------------------------------------------------


async def test_neighbour_selection_threshold_top_k_and_organization(
    world: World, qdrant: FakeQdrant, refreshed: list[list[UUID]]
) -> None:
    a, near1, near2, near3, far = [await world.doc() for _ in range(5)]
    foreign = await world.doc(1)
    put_chunks(qdrant, a, [angle(0.0)])
    put_chunks(qdrant, near1, [angle(0.02)])
    put_chunks(qdrant, near2, [angle(0.05)])
    put_chunks(qdrant, near3, [angle(0.1)])
    put_chunks(qdrant, far, [[0.0, 1.0, 0.0, 0.0]])
    # Identical vector, other organization: never a neighbour.
    put_chunks(qdrant, foreign, [angle(0.0)])
    for doc in (near1, near2, near3, far):
        await SimilarBuilder().build(world.session, doc)
    await SimilarBuilder().build(world.session, foreign)
    relations = await build(world, a)
    ids = targets(a, relations)
    # top_k=2 keeps the two best; near3 is a candidate only (is a in near3's top 2? no, a is
    # third-nearest for it after near1 and near2), far is below the threshold.
    assert ids == {str(near1.id), str(near2.id)}
    assert str(foreign.id) not in ids
    assert all(
        r.relation_type == DocumentRelationType.SIMILAR_TO
        and r.source == RelationSource.SIMILARITY
        and r.organization_id == str(a.organization_id)
        for r in relations
    )
    best = max(relations, key=lambda r: r.confidence)
    assert best.properties["score"] == best.confidence
    # Every search used the organization filter of the document being built.
    for search in qdrant.searches:
        if search["op"] == "query":
            assert search["filter"].must[0].key == "organization_id"


async def test_candidate_past_top_k_is_kept_when_it_lists_the_document(
    world: World, qdrant: FakeQdrant, refreshed: list[list[UUID]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_similar_top_k", 1)
    a, b, c = await world.doc(), await world.doc(), await world.doc()
    put_chunks(qdrant, a, [angle(0.0)])
    put_chunks(qdrant, b, [angle(-0.04)])
    put_chunks(qdrant, c, [angle(0.05)])
    await SimilarBuilder().build(world.session, b)
    await SimilarBuilder().build(world.session, c)
    # a's own best is b; c ranks second for a, and a is c's best -> c's edge is kept.
    ids = targets(a, await build(world, a))
    assert ids == {str(b.id), str(c.id)}
    # Now b is closer to c than a is: a is no longer in c's top 1, so c's edge is dropped.
    drop_chunks(qdrant, b)
    put_chunks(qdrant, b, [angle(0.049)])
    await SimilarBuilder().build(world.session, b)
    await SimilarBuilder().build(world.session, c)
    assert targets(a, await build(world, a)) == {str(b.id)}


async def test_factor_one_searches_only_top_k(
    world: World, qdrant: FakeQdrant, refreshed: list[list[UUID]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_similar_top_k", 1)
    monkeypatch.setattr(settings, "graph_similar_candidate_factor", 1)
    a, b, c = await world.doc(), await world.doc(), await world.doc()
    for doc, x in ((a, 0.0), (b, -0.04), (c, 0.05)):
        put_chunks(qdrant, doc, [angle(x)])
    await SimilarBuilder().build(world.session, b)
    await SimilarBuilder().build(world.session, c)
    assert targets(a, await build(world, a)) == {str(b.id)}


async def test_inactive_and_foreign_documents_are_never_endpoints(
    world: World, qdrant: FakeQdrant, refreshed: list[list[UUID]]
) -> None:
    a = await world.doc()
    gone = await world.doc(status="deleted")
    live = await world.doc()
    put_chunks(qdrant, a, [angle(0.0)])
    put_chunks(qdrant, gone, [angle(0.01)])
    put_chunks(qdrant, live, [angle(0.02)])
    await SimilarBuilder().build(world.session, gone)
    await SimilarBuilder().build(world.session, live)
    # A point named after a document id that does not exist in Postgres at all.
    ghost = uuid4()
    repo = DocumentVectorRepository()
    await repo.upsert(
        organization_id=a.organization_id,
        document_id=ghost,
        mean=MeanVector([1.0, 0.0, 0.0, 0.0], "g", 1, 0),
    )
    assert targets(a, await build(world, a)) == {str(live.id)}


async def test_refresh_queues_previous_and_new_neighbours_only_on_change(
    world: World, qdrant: FakeQdrant, refreshed: list[list[UUID]]
) -> None:
    a, b = await world.doc(), await world.doc()
    put_chunks(qdrant, a, [angle(0.0)])
    put_chunks(qdrant, b, [angle(0.01)])
    await SimilarBuilder().build(world.session, b)
    refreshed.clear()
    # First build of a: vector is new -> its neighbour b is queued.
    await build(world, a)
    assert [set(call) for call in refreshed] == [{b.id}]
    # Same vectors again: nothing changed, nothing queued, and nothing is rewritten.
    refreshed.clear()
    writes = qdrant.upserts
    await build(world, a)
    assert refreshed == [] and qdrant.upserts == writes
    # The document moves away from b and next to c: b (previous) and c (new) are queued.
    c = await world.doc()
    put_chunks(qdrant, c, [[0.0, 1.0, 0.0, 0.0]])
    await SimilarBuilder().build(world.session, c)
    refreshed.clear()
    drop_chunks(qdrant, a)
    put_chunks(qdrant, a, [[0.05, 1.0, 0.0, 0.0]])
    relations = await build(world, a)
    assert targets(a, relations) == {str(c.id)}
    assert {i for call in refreshed for i in call} == {b.id, c.id}


async def test_no_vectors_removes_the_point_and_queues_previous_neighbours(
    world: World, qdrant: FakeQdrant, refreshed: list[list[UUID]]
) -> None:
    a, b = await world.doc(), await world.doc()
    put_chunks(qdrant, a, [angle(0.0)])
    put_chunks(qdrant, b, [angle(0.01)])
    await SimilarBuilder().build(world.session, b)
    assert targets(a, await build(world, a)) == {str(b.id)}
    refreshed.clear()
    drop_chunks(qdrant, a)
    assert await build(world, a) == []
    assert [set(call) for call in refreshed] == [{b.id}]
    repo = DocumentVectorRepository()
    assert await repo.get_stored(organization_id=a.organization_id, document_id=a.id) is None
    # Never stored and no vectors: nothing to refresh.
    lonely = await world.doc()
    refreshed.clear()
    assert await build(world, lonely) == []
    assert refreshed == []


async def test_new_generation_rewrites_the_point(
    world: World, qdrant: FakeQdrant, refreshed: list[list[UUID]], monkeypatch: pytest.MonkeyPatch
) -> None:
    a = await world.doc()
    put_chunks(qdrant, a, [angle(0.0)])
    await build(world, a)
    writes = qdrant.upserts

    async def other_generation(self: Any) -> tuple[str, int, int]:
        return CHUNKS, SIZE, 5

    monkeypatch.setattr(DocumentVectorRepository, "_source", other_generation)
    await build(world, a)
    assert qdrant.upserts == writes + 1


async def test_disabled_returns_nothing_and_touches_no_qdrant(
    world: World, qdrant: FakeQdrant, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_similarity_enabled", False)
    a = await world.doc()
    put_chunks(qdrant, a, [angle(0.0)])
    assert await build(world, a) == []
    assert qdrant.searches == [] and qdrant.upserts == 0


async def test_qdrant_failure_propagates_so_the_sync_keeps_existing_edges(
    world: World, qdrant: FakeQdrant, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = await world.doc()
    put_chunks(qdrant, a, [angle(0.0)])

    def boom(**_: Any) -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr(qdrant, "scroll", boom)
    with pytest.raises(RuntimeError):
        await build(world, a)


def test_similar_builder_is_registered(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "similar" not in [b.name for b in relation_builders.metadata_relation_builders()]
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    names = [b.name for b in relation_builders.metadata_relation_builders()]
    assert "similar" in names and "shares_entity" in names


async def test_call_awaits_async_clients_and_client_selection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def coroutine(**kwargs: Any) -> Any:
        return kwargs["value"]

    assert await dvr._call(coroutine, value=3) == 3
    monkeypatch.setattr(qdrant_module, "qdrant_client", None)
    monkeypatch.setattr(qdrant_module, "get_async_write_client", lambda: "write")
    monkeypatch.setattr(qdrant_module, "get_async_search_client", lambda: "search")
    assert DocumentVectorRepository._client(write=True) == "write"
    assert DocumentVectorRepository._client(write=False) == "search"
