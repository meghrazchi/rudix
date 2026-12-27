"""Document lifecycle in the relationship graph (R14-04): delete, re-sync, isolation.

No Neo4j: ``graph_relation_fakes.FakeGraph`` applies the repositories' Cypher in memory.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from graph_relation_fakes import FakeGraph, element_id

import app.clients.neo4j_client as neo4j_module
from app.core.config import settings
from app.domains.graph.repositories import document_graph_deletion as deletion
from app.domains.graph.repositories.document_graph_deletion import (
    DocumentGraphDeletion,
    delete_document_graph,
)
from app.domains.graph.repositories.document_relation_repository import (
    DocumentRelationRepository,
)
from app.domains.graph.repositories.document_repository import DocumentGraphRepository
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.graph_relation_service import (
    INACTIVE_DOCUMENT_STATUSES,
    GraphRelationService,
)
from app.domains.graph.services.graph_service import GraphService
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES

pytestmark = pytest.mark.isolation

ORG_A = "11111111-1111-1111-1111-111111111111"
ORG_B = "22222222-2222-2222-2222-222222222222"
DOC_1 = "aaaaaaaa-0000-0000-0000-000000000001"
DOC_2 = "aaaaaaaa-0000-0000-0000-000000000002"
DOC_3 = "aaaaaaaa-0000-0000-0000-000000000003"
CHUNK_1 = "cccccccc-0000-0000-0000-000000000001"
CHUNK_2 = "cccccccc-0000-0000-0000-000000000002"

T = DocumentRelationType


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    fake = FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


def _rel(org: str, t: DocumentRelationType, from_id: str, to_id: str) -> DocumentRelation:
    return DocumentRelation(
        organization_id=org,
        relation_type=t,
        from_id=from_id,
        to_id=to_id,
        source=RelationSource.METADATA,
    )


def _seed(org: str) -> list[DocumentRelation]:
    rows = [
        _rel(org, T.SUPERSEDES, DOC_1, DOC_2),
        _rel(org, T.VERSION_OF, DOC_3, DOC_1),
        _rel(org, T.HAS_CHUNK, DOC_1, CHUNK_1),
        _rel(org, T.IN_COLLECTION, DOC_1, "col-only-doc1"),
        _rel(org, T.IN_COLLECTION, DOC_1, "col-shared"),
        _rel(org, T.IN_COLLECTION, DOC_2, "col-shared"),
        _rel(org, T.HAS_TOPIC, DOC_1, "topic-1"),
        _rel(org, T.IN_FOLDER, DOC_1, "folder-child"),
        _rel(org, T.CHILD_OF, "folder-child", "folder-parent"),
        _rel(org, T.CHILD_OF, "folder-parent", "folder-root"),
        _rel(org, T.IN_FOLDER, DOC_2, "folder-root"),
    ]

    async def write() -> None:
        repository = DocumentRelationRepository()
        for row in rows:
            await repository.upsert_relations(
                organization_id=org, relation_type=row.relation_type, rows=[row.write_params()]
            )

    asyncio.run(write())
    return rows


def _seed_entity_facts(graph: FakeGraph, org: str) -> None:
    """An evidence chunk and an extraction run of DOC_1, as graph_extract leaves them."""
    graph.nodes[("Chunk", org, CHUNK_2)] = {"organization_id": org, "source_document_id": DOC_1}
    graph.add_edge("EVIDENCE_FOR", ("Chunk", org, CHUNK_2), ("Entity", org, "entity-1"))
    graph.add_edge("HAS_EXTRACTION_RUN", ("Document", org, DOC_1), ("ExtractionRun", org, "run"))


def _touching(graph: FakeGraph, org: str, document_id: str) -> list[dict[str, Any]]:
    anchor = ("Document", org, document_id)
    return [r for r in graph.rels.values() if anchor in (r["start"], r["end"])]


def test_inactive_statuses_are_shared_by_builders_and_the_sync() -> None:
    assert INACTIVE_STATUSES == INACTIVE_DOCUMENT_STATUSES
    assert set(INACTIVE_DOCUMENT_STATUSES) == {"deleted", "deleting", "delete_requested"}


def test_delete_leaves_no_orphans_and_names_related_documents(graph: FakeGraph) -> None:
    _seed(ORG_A)
    _seed_entity_facts(graph, ORG_A)

    result = asyncio.run(delete_document_graph(organization_id=ORG_A, document_id=DOC_1))

    assert result is not None
    assert result.document_node is True
    assert result.document_relations == 7
    assert result.chunks == 2
    assert result.extraction_runs == 1
    # col-only-doc1, topic-1, folder-child, then folder-parent (emptied by the child).
    assert result.pruned_nodes == 4
    assert result.related_document_ids == sorted([DOC_2, DOC_3])

    assert ("Document", ORG_A, DOC_1) not in graph.nodes
    assert _touching(graph, ORG_A, DOC_1) == []
    assert not [n for n, p in graph.nodes.items() if p.get("source_document_id") == DOC_1]
    for gone in ("col-only-doc1", "topic-1", "folder-child", "folder-parent"):
        assert not [n for n in graph.nodes if n[2] == gone]
    assert ("ExtractionRun", ORG_A, "run") not in graph.nodes
    # Shared nodes and the other documents' own relations stay.
    assert ("Collection", ORG_A, "col-shared") in graph.nodes
    assert ("Folder", ORG_A, "folder-root") in graph.nodes
    assert {r["type"] for r in _touching(graph, ORG_A, DOC_2)} == {"IN_COLLECTION", "IN_FOLDER"}
    # Nothing left without an edge, other than the deleted document's former neighbours.
    linked = {n for r in graph.rels.values() for n in (r["start"], r["end"])}
    orphans = set(graph.nodes) - linked
    assert orphans <= {("Document", ORG_A, DOC_3), ("Entity", ORG_A, "entity-1")}


def test_delete_is_scoped_to_the_organization(graph: FakeGraph) -> None:
    rows_b = _seed(ORG_B)
    _seed_entity_facts(graph, ORG_B)
    _seed(ORG_A)
    before_b = sorted(k for k, r in graph.rels.items() if r["props"]["organization_id"] == ORG_B)
    nodes_b = sorted(n for n in graph.nodes if n[1] == ORG_B)

    asyncio.run(delete_document_graph(organization_id=ORG_A, document_id=DOC_1))

    after_b = sorted(k for k, r in graph.rels.items() if r["props"]["organization_id"] == ORG_B)
    assert after_b == before_b
    assert len(before_b) == len(rows_b) + 2  # plus the evidence and extraction-run edges
    assert sorted(n for n in graph.nodes if n[1] == ORG_B) == nodes_b
    assert ("Document", ORG_B, DOC_1) in graph.nodes


def test_delete_ignores_related_nodes_of_another_organization() -> None:
    graph = FakeGraph()
    graph.add_edge("SUPERSEDES", ("Document", ORG_A, DOC_1), ("Document", ORG_B, DOC_2))
    graph.add_edge("IN_COLLECTION", ("Document", ORG_A, DOC_1), ("Collection", ORG_B, "col"))
    out = graph.delete_document(
        "relations",
        {
            "organization_id": ORG_A,
            "document_id": DOC_1,
            "relation_types": ["SUPERSEDES", "IN_COLLECTION"],
        },
    )
    assert out == [{"total": 2, "related_ids": [], "endpoints": []}]
    # A pruning candidate of another organization is never touched.
    graph.nodes[("Collection", ORG_B, "col")] = {"organization_id": ORG_B}
    pruned = graph.delete_document(
        "prune",
        {"organization_id": ORG_A, "endpoints": [element_id(("Collection", ORG_B, "col"))]},
    )
    assert pruned == [{"total": 0}]


def test_delete_again_changes_nothing(graph: FakeGraph) -> None:
    _seed(ORG_A)
    asyncio.run(delete_document_graph(organization_id=ORG_A, document_id=DOC_1))
    nodes, rels = dict(graph.nodes), dict(graph.rels)

    again = asyncio.run(delete_document_graph(organization_id=ORG_A, document_id=DOC_1))

    assert again == DocumentGraphDeletion()
    assert graph.nodes == nodes and graph.rels == rels


def test_delete_without_graph_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    out = asyncio.run(delete_document_graph(organization_id=ORG_A, document_id=DOC_1))
    assert out == DocumentGraphDeletion()


def test_failed_delete_returns_none_and_logs_no_detail(
    graph: FakeGraph, caplog: pytest.LogCaptureFixture
) -> None:
    _seed(ORG_A)
    graph.fail_writes = {graph.write_transactions}

    out = asyncio.run(
        DocumentGraphRepository().delete_document_graph(organization_id=ORG_A, document_id=DOC_1)
    )

    assert out is None
    assert ("Document", ORG_A, DOC_1) in graph.nodes
    assert "secret-host" not in caplog.text


def test_prune_walks_one_level_per_pass_and_stops() -> None:
    calls: list[list[str]] = []
    totals = iter([2, 1, 0])

    class _Tx:
        async def run(self, cypher: str, **params: Any) -> Any:
            assert cypher == deletion.PRUNE_ENDPOINTS_CYPHER
            calls.append(params["endpoints"])
            return SimpleNamespace(data=AsyncMock(return_value=[{"total": next(totals)}]))

    assert asyncio.run(deletion._prune(_Tx(), ORG_A, ["a", "b"])) == 3
    assert calls == [["a", "b"]] * 3


def test_relations_step_without_records_counts_nothing() -> None:
    class _Tx:
        async def run(self, cypher: str, **params: Any) -> Any:
            return SimpleNamespace(data=AsyncMock(return_value=[]))

    out = asyncio.run(deletion._delete(_Tx(), ORG_A, DOC_1))
    assert out == DocumentGraphDeletion()


# ---------------------------------------------------------------------------
# GraphService.clear_document_graph_facts
# ---------------------------------------------------------------------------


def _service(deleted: DocumentGraphDeletion | None) -> tuple[GraphService, list[str]]:
    order: list[str] = []
    svc = GraphService()

    def step(name: str, value: Any) -> AsyncMock:
        async def run(**_: Any) -> Any:
            order.append(name)
            return value

        return AsyncMock(side_effect=run)

    svc._evidence = SimpleNamespace(  # type: ignore[assignment]
        delete_evidence_for_document=step("evidence", 1),
        delete_orphan_chunks_for_document=step("orphan_chunks", 2),
    )
    svc._relations = SimpleNamespace(  # type: ignore[assignment]
        delete_relations_for_document=step("relations", 3)
    )
    svc._entities = SimpleNamespace(  # type: ignore[assignment]
        delete_aliases_for_document=step("aliases", 4),
        delete_orphan_entities=step("orphan_entities", 5),
    )
    svc._documents = SimpleNamespace(  # type: ignore[assignment]
        delete_document_graph=step("document_graph", deleted)
    )
    return svc, order


def test_clearing_entity_facts_keeps_the_document_graph() -> None:
    svc, order = _service(DocumentGraphDeletion(document_node=True))
    out = asyncio.run(svc.clear_document_graph_facts(organization_id=ORG_A, document_id=DOC_1))
    assert "document_graph" not in order
    assert out["document_node_deleted"] is False
    assert "related_document_ids" not in out


def test_full_delete_removes_the_node_before_the_orphan_sweeps() -> None:
    gone = DocumentGraphDeletion(
        document_relations=6,
        chunks=3,
        extraction_runs=1,
        document_node=True,
        pruned_nodes=2,
        related_document_ids=[DOC_2],
    )
    svc, order = _service(gone)
    out = asyncio.run(
        svc.clear_document_graph_facts(
            organization_id=ORG_A, document_id=DOC_1, delete_document_node=True
        )
    )
    assert order.index("document_graph") < order.index("orphan_chunks")
    assert out == {
        "evidence_deleted": 1,
        "relations_deleted": 3,
        "aliases_deleted": 4,
        "chunks_deleted": 5,
        "orphan_entities_deleted": 5,
        "document_node_deleted": True,
        "document_relations_deleted": 6,
        "extraction_runs_deleted": 1,
        "pruned_nodes": 2,
        "related_document_ids": [DOC_2],
        "document_graph_delete_failed": False,
    }


def test_full_delete_reports_a_failed_graph_delete() -> None:
    svc, _ = _service(None)
    out = asyncio.run(
        svc.clear_document_graph_facts(
            organization_id=ORG_A, document_id=DOC_1, delete_document_node=True
        )
    )
    assert out["document_graph_delete_failed"] is True
    assert out["document_node_deleted"] is False
    assert out["related_document_ids"] == []


# ---------------------------------------------------------------------------
# Relation sync of a document on its way out, and re-sync idempotency
# ---------------------------------------------------------------------------


class _Builder:
    name = "fixed"
    relation_types = (T.SUPERSEDES, T.IN_COLLECTION)

    def __init__(self, rows: list[DocumentRelation]) -> None:
        self.rows = rows

    async def build(self, session: Any, document: Any) -> list[DocumentRelation]:
        return self.rows


def _sync_service(status: str, rows: list[DocumentRelation]) -> GraphRelationService:
    document = SimpleNamespace(id=DOC_1, organization_id=ORG_A, status=status)
    documents = SimpleNamespace(get_document=AsyncMock(return_value=document))
    return GraphRelationService([_Builder(rows)], documents=documents)  # type: ignore[arg-type]


def test_resync_after_reingest_does_not_duplicate(graph: FakeGraph) -> None:
    rows = [_rel(ORG_A, T.SUPERSEDES, DOC_1, DOC_2), _rel(ORG_A, T.IN_COLLECTION, DOC_1, "c")]
    service = _sync_service("indexed", rows)
    first = asyncio.run(service.sync_document(None, ORG_A, DOC_1))  # type: ignore[arg-type]
    writes = graph.write_transactions
    again = asyncio.run(service.sync_document(None, ORG_A, DOC_1))  # type: ignore[arg-type]

    assert first.created == 2
    assert again.created == 0 and again.unchanged == 2
    assert graph.write_transactions == writes
    assert len(graph.relations(ORG_A)) == 2


@pytest.mark.parametrize("status", INACTIVE_DOCUMENT_STATUSES)
def test_sync_of_a_document_on_its_way_out_removes_and_never_recreates(
    graph: FakeGraph, status: str
) -> None:
    rows = [_rel(ORG_A, T.SUPERSEDES, DOC_1, DOC_2), _rel(ORG_A, T.IN_COLLECTION, DOC_1, "c")]
    asyncio.run(_sync_service("indexed", rows).sync_document(None, ORG_A, DOC_1))  # type: ignore[arg-type]
    assert len(graph.relations(ORG_A)) == 2

    leaving = asyncio.run(_sync_service(status, rows).sync_document(None, ORG_A, DOC_1))  # type: ignore[arg-type]
    assert leaving.document_found is True
    assert leaving.deleted == 2 and graph.relations(ORG_A) == []

    asyncio.run(delete_document_graph(organization_id=ORG_A, document_id=DOC_1))
    late = asyncio.run(_sync_service(status, rows).sync_document(None, ORG_A, DOC_1))  # type: ignore[arg-type]
    assert late.created == 0
    assert ("Document", ORG_A, DOC_1) not in graph.nodes


# ---------------------------------------------------------------------------
# Entity fact clearing never matches document relations
# ---------------------------------------------------------------------------


def test_entity_relation_delete_skips_document_and_folder_edges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.domains.graph.repositories import relation_repository as module

    seen: list[str] = []

    class _Tx:
        async def run(self, cypher: str, **params: Any) -> Any:
            seen.append(cypher)
            return SimpleNamespace(data=AsyncMock(return_value=[{"cnt": 1}]))

    class _Session:
        async def __aenter__(self) -> _Session:
            return self

        async def __aexit__(self, *_: Any) -> bool:
            return False

        async def execute_write(self, fn: Any) -> Any:
            return await fn(_Tx())

    driver = SimpleNamespace(session=lambda **_: _Session())
    monkeypatch.setattr(
        module, "_get_driver_and_settings", lambda: (driver, SimpleNamespace(neo4j_database="n"))
    )
    out = asyncio.run(
        module.RelationRepository().delete_relations_for_document(
            organization_id=ORG_A, document_id=DOC_1
        )
    )
    assert out == 1
    assert "MATCH (a)-[r]->()" in seen[0]
    assert "AND NOT (a:Document OR a:Folder)" in seen[0]
