"""Permission-safe document relation reads (R14-07).

Neo4j is ``QueryFakeGraph``, which evaluates the generated Cypher's predicates in Python.
Covers ordering, the readable-document rule on every node a read reaches (leak
regression), organization isolation, hop and limit caps, validation and safe errors.
"""

from __future__ import annotations

from typing import Any

import pytest
from graph_relation_query_fakes import QueryFakeGraph

import app.clients.neo4j_client as neo4j_module
from app.core.config import settings
from app.domains.graph.repositories import document_relation_queries as q
from app.domains.graph.repositories.document_relation_queries import (
    DocumentRelationQueries,
    GraphReadFailed,
    resolve_types,
)
from app.domains.graph.schemas.document_relation_reads import (
    DOCUMENT_TO_DOCUMENT_TYPES,
    RelationPath,
)
from app.domains.graph.schemas.document_relations import DocumentRelationType

ORG = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
T = DocumentRelationType
queries = DocumentRelationQueries()


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> QueryFakeGraph:
    fake = QueryFakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(settings, "graph_relation_min_confidence", 0.5)
    monkeypatch.setattr(settings, "graph_relation_query_max_limit", 50)
    monkeypatch.setattr(settings, "graph_relation_recency_days", 180)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


def _ids(rows: list[Any]) -> list[str]:
    return [row.document_id for row in rows]


# --- related_documents -------------------------------------------------------


async def test_related_documents_ordered_by_weight_confidence_and_recency(
    graph: QueryFakeGraph,
) -> None:
    graph.add_relation("SUPERSEDES", ORG, "a", "b", confidence=1.0)
    graph.add_relation("SIMILAR_TO", ORG, "a", "c", confidence=0.9, score=0.9)
    graph.add_relation(
        "REFERENCES", ORG, "d", "a", confidence=0.9, anchor="see A", match="exact_title"
    )
    graph.add_relation(
        "VERSION_OF", ORG, "a", "e", confidence=1.0, updated_at="2020-01-01T00:00:00+00:00"
    )

    rows = await queries.related_documents(organization_id=ORG, document_id="a")

    assert _ids(rows) == ["b", "d", "c", "e"]
    assert rows[0].relation_type is T.SUPERSEDES and rows[0].direction == "out"
    ref = rows[1]
    assert ref.direction == "in" and ref.source == "metadata" and ref.confidence == 0.9
    assert ref.properties == {"anchor": "see A", "match": "exact_title"}
    assert rows[3].score < 0.5  # an old relation decays
    cypher, params = graph.read_queries[-1]
    assert "-[r:VERSION_OF|SUPERSEDES|" in cypher and "LIMIT $limit" in cypher
    assert params["organization_id"] == ORG and params["allowed_document_ids"] is None
    assert params["weights"]["SUPERSEDES"] == 1.0


async def test_related_documents_types_limit_and_confidence_floor(graph: QueryFakeGraph) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "b", confidence=0.4, match="normalized_title")
    graph.add_relation("REFERENCES", ORG, "a", "c", confidence=0.9)
    graph.add_relation("SIMILAR_TO", ORG, "a", "d", confidence=0.95)

    # REFERENCES candidates (0.4) are not traversed by default.
    rows = await queries.related_documents(
        organization_id=ORG, document_id="a", types=["references"]
    )
    assert _ids(rows) == ["c"]
    rows = await queries.related_documents(
        organization_id=ORG, document_id="a", types=[T.REFERENCES], min_confidence=0.3
    )
    assert _ids(rows) == ["c", "b"]
    rows = await queries.related_documents(organization_id=ORG, document_id="a", limit=1)
    assert len(rows) == 1


async def test_related_documents_limit_is_capped_server_side(
    graph: QueryFakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "graph_relation_query_max_limit", 3)
    for i in range(6):
        graph.add_relation("SIMILAR_TO", ORG, "a", f"n{i}", confidence=0.9)
    rows = await queries.related_documents(organization_id=ORG, document_id="a", limit=999)
    assert len(rows) == 3
    assert graph.read_queries[-1][1]["limit"] == 3
    await queries.related_documents(organization_id=ORG, document_id="a", limit=0)
    assert graph.read_queries[-1][1]["limit"] == 1


@pytest.mark.isolation
async def test_unreadable_document_never_appears_in_related(graph: QueryFakeGraph) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "secret", confidence=1.0)
    graph.add_relation("REFERENCES", ORG, "a", "b", confidence=1.0)

    rows = await queries.related_documents(
        organization_id=ORG, document_id="a", allowed_document_ids=["a", "b"]
    )
    assert _ids(rows) == ["b"]
    # The caller cannot read the anchor itself: nothing, and no graph read.
    reads = graph.reads
    rows = await queries.related_documents(
        organization_id=ORG, document_id="secret", allowed_document_ids=["a", "b"]
    )
    assert rows == [] and graph.reads == reads
    assert (
        await queries.related_documents(
            organization_id=ORG, document_id="a", allowed_document_ids=[]
        )
        == []
    )


@pytest.mark.isolation
async def test_related_documents_never_cross_organizations(graph: QueryFakeGraph) -> None:
    graph.add_relation("SIMILAR_TO", ORG, "a", "b")
    # An edge stamped with another organization, and an endpoint in another organization.
    graph.add_relation("SIMILAR_TO", ORG, "a", "c", rel_org=OTHER)
    graph.add_relation("SIMILAR_TO", ORG, "a", "x", b_org=OTHER)
    graph.add_relation("SIMILAR_TO", OTHER, "a", "y")

    assert _ids(await queries.related_documents(organization_id=ORG, document_id="a")) == ["b"]
    assert _ids(await queries.related_documents(organization_id=OTHER, document_id="a")) == ["y"]
    assert {params["organization_id"] for _, params in graph.read_queries} == {ORG, OTHER}


# --- relation_path -----------------------------------------------------------


async def test_relation_path_is_shortest_and_bounded(graph: QueryFakeGraph) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "b")
    graph.add_relation("SIMILAR_TO", ORG, "b", "c", confidence=0.9)
    graph.add_relation("VERSION_OF", ORG, "c", "d")
    graph.add_relation("VERSION_OF", ORG, "d", "e")

    path = await queries.relation_path(
        organization_id=ORG, from_document_id="a", to_document_id="d"
    )
    assert isinstance(path, RelationPath)
    assert path.document_ids == ["a", "b", "c", "d"] and path.hops == 3
    assert [r.relation_type for r in path.relations] == [T.REFERENCES, T.SIMILAR_TO, T.VERSION_OF]
    assert path.relations[1].from_document_id == "b" and path.relations[1].confidence == 0.9
    # Four hops away: out of reach, and max_hops is clamped to 3.
    assert (
        await queries.relation_path(
            organization_id=ORG, from_document_id="a", to_document_id="e", max_hops=9
        )
        is None
    )
    assert "*1..3]" in graph.read_queries[-1][0]
    await queries.relation_path(
        organization_id=ORG, from_document_id="a", to_document_id="e", max_hops=0
    )
    assert "*1..1]" in graph.read_queries[-1][0]


@pytest.mark.isolation
async def test_relation_path_never_walks_through_unreadable_documents(
    graph: QueryFakeGraph,
) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "secret")
    graph.add_relation("REFERENCES", ORG, "secret", "b")
    allowed = ["a", "b", "c"]

    assert (
        await queries.relation_path(
            organization_id=ORG,
            from_document_id="a",
            to_document_id="b",
            allowed_document_ids=allowed,
        )
        is None
    )
    graph.add_relation("SIMILAR_TO", ORG, "a", "c", confidence=0.9)
    graph.add_relation("SIMILAR_TO", ORG, "c", "b", confidence=0.9)
    path = await queries.relation_path(
        organization_id=ORG,
        from_document_id="a",
        to_document_id="b",
        allowed_document_ids=allowed,
    )
    assert path is not None and path.document_ids == ["a", "c", "b"]
    # An unreadable endpoint: no graph read at all.
    reads = graph.reads
    assert (
        await queries.relation_path(
            organization_id=ORG,
            from_document_id="a",
            to_document_id="secret",
            allowed_document_ids=allowed,
        )
        is None
    )
    assert graph.reads == reads


@pytest.mark.isolation
async def test_relation_path_stays_in_the_organization(graph: QueryFakeGraph) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "b", rel_org=OTHER)
    assert (
        await queries.relation_path(organization_id=ORG, from_document_id="a", to_document_id="b")
        is None
    )
    assert (
        await queries.relation_path(organization_id=OTHER, from_document_id="a", to_document_id="b")
        is None
    )


async def test_relation_path_rejects_the_same_document(graph: QueryFakeGraph) -> None:
    with pytest.raises(ValueError, match="must differ"):
        await queries.relation_path(organization_id=ORG, from_document_id="a", to_document_id="a")


# --- neighbourhood -----------------------------------------------------------


async def test_neighbourhood_depth_scores_and_edges(graph: QueryFakeGraph) -> None:
    graph.add_relation("SUPERSEDES", ORG, "a", "b")
    graph.add_relation("SIMILAR_TO", ORG, "b", "c", confidence=0.8)
    graph.add_relation("SIMILAR_TO", ORG, "c", "d", confidence=0.8)

    one = await queries.neighbourhood(organization_id=ORG, document_ids=["a"])
    assert [(n.document_id, n.hops) for n in one.nodes] == [("b", 1)]
    assert [(e.from_document_id, e.to_document_id) for e in one.edges] == [("a", "b")]

    two = await queries.neighbourhood(organization_id=ORG, document_ids=["a"], depth=9)
    assert [(n.document_id, n.hops) for n in two.nodes] == [("b", 1), ("c", 2)]
    assert two.nodes[1].score == pytest.approx(1.0 * 0.7 * 0.8)
    assert "*1..2]" in graph.read_queries[-2][0]
    assert len(two.edges) == 2 and two.seed_document_ids == ["a"]


@pytest.mark.isolation
async def test_neighbourhood_drops_unreadable_seeds_nodes_and_paths(
    graph: QueryFakeGraph,
) -> None:
    graph.add_relation("REFERENCES", ORG, "a", "secret")
    graph.add_relation("REFERENCES", ORG, "secret", "b")
    graph.add_relation("REFERENCES", ORG, "a", "c")
    graph.add_relation("REFERENCES", ORG, "a", "x", rel_org=OTHER)
    allowed = ["a", "b", "c"]

    hood = await queries.neighbourhood(
        organization_id=ORG, document_ids=["a", "secret"], depth=2, allowed_document_ids=allowed
    )
    assert hood.seed_document_ids == ["a"]
    assert [n.document_id for n in hood.nodes] == ["c"]
    assert all("secret" not in (e.from_document_id, e.to_document_id) for e in hood.edges)
    reads = graph.reads
    empty = await queries.neighbourhood(
        organization_id=ORG, document_ids=["secret"], allowed_document_ids=allowed
    )
    assert empty.nodes == [] and empty.seed_document_ids == [] and graph.reads == reads


async def test_neighbourhood_caps_seeds_and_skips_edges_without_nodes(
    graph: QueryFakeGraph,
) -> None:
    seeds = [f"s{i:03d}" for i in range(80)]
    hood = await queries.neighbourhood(organization_id=ORG, document_ids=seeds, limit=500)
    assert hood.nodes == [] and len(hood.seed_document_ids) == 50
    assert len(graph.read_queries) == 1  # no edge query without nodes
    assert graph.read_queries[0][1]["limit"] == 50


# --- validation, graph off, safe errors ------------------------------------------


def test_resolve_types_validates_against_document_to_document_types() -> None:
    assert resolve_types(None) == DOCUMENT_TO_DOCUMENT_TYPES
    assert resolve_types(["similar_to", T.SUPERSEDES]) == (T.SUPERSEDES, T.SIMILAR_TO)
    for bad, message in (
        (["NOPE"], "unknown relation type"),
        (["IN_COLLECTION"], "not a document-to-document"),
        ([], "at least one"),
    ):
        with pytest.raises(ValueError, match=message):
            resolve_types(bad)


async def test_reads_are_empty_when_the_graph_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    assert not queries.is_available()
    assert await queries.related_documents(organization_id=ORG, document_id="a") == []
    assert (
        await queries.relation_path(organization_id=ORG, from_document_id="a", to_document_id="b")
        is None
    )
    hood = await queries.neighbourhood(organization_id=ORG, document_ids=["a"])
    assert hood.nodes == [] and hood.edges == []


async def test_failed_read_raises_a_safe_error(
    graph: QueryFakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph.fail_reads = True
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(q.logger, "warning", lambda event, **kw: logged.append({"e": event, **kw}))
    for call in (
        queries.related_documents(organization_id=ORG, document_id="a"),
        queries.relation_path(organization_id=ORG, from_document_id="a", to_document_id="b"),
        queries.neighbourhood(organization_id=ORG, document_ids=["a"]),
    ):
        with pytest.raises(GraphReadFailed) as info:
            await call
        assert "secret-host" not in str(info.value)
    assert [entry["query"] for entry in logged] == [
        "related_documents",
        "relation_path",
        "neighbourhood",
    ]
    assert all(entry["error"] == "RuntimeError" for entry in logged)
    assert "secret-host" not in repr(logged)


async def test_empty_records_are_handled(graph: QueryFakeGraph) -> None:
    graph.add_document(ORG, "a")
    assert await queries.related_documents(organization_id=ORG, document_id="a") == []
    assert (
        await queries.relation_path(organization_id=ORG, from_document_id="a", to_document_id="z")
        is None
    )
