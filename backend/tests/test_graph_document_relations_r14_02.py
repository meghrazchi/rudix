"""Document relation model and repository (R14-02): validation, Cypher, batched writes.

No Neo4j: ``graph_relation_fakes.FakeGraph`` applies the repository's Cypher in memory.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from typing import Any

import pytest
from graph_relation_fakes import FakeGraph
from pydantic import ValidationError

import app.clients.neo4j_client as neo4j_module
from app.core.config import settings
from app.domains.graph.repositories import document_relation_repository as repo
from app.domains.graph.repositories.document_relation_repository import (
    DocumentRelationRepository,
)
from app.domains.graph.schema import DOCUMENT_RELATIONSHIP_TYPES, NODE_KEYS
from app.domains.graph.schemas.document_relations import (
    RELATION_ENDPOINTS,
    SYMMETRIC_RELATION_TYPES,
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
    relation_id_for,
)

ORG_A = "11111111-1111-1111-1111-111111111111"
ORG_B = "22222222-2222-2222-2222-222222222222"
DOC_1 = "aaaaaaaa-0000-0000-0000-000000000001"
DOC_2 = "aaaaaaaa-0000-0000-0000-000000000002"


def _rel(t: DocumentRelationType = DocumentRelationType.SUPERSEDES, **kw: Any) -> DocumentRelation:
    values: dict[str, Any] = {
        "organization_id": ORG_A,
        "relation_type": t,
        "from_id": DOC_1,
        "to_id": DOC_2,
        "source": RelationSource.METADATA,
    }
    values.update(kw)
    return DocumentRelation(**values)


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    fake = FakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(settings, "graph_write_batch_size", 2)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


def test_type_enum_matches_the_schema_vocabulary() -> None:
    assert tuple(t.value for t in DocumentRelationType) == DOCUMENT_RELATIONSHIP_TYPES
    assert set(RELATION_ENDPOINTS) == set(DocumentRelationType)
    for from_label, to_label in RELATION_ENDPOINTS.values():
        assert from_label in NODE_KEYS and to_label in NODE_KEYS


def test_relation_id_is_deterministic_and_scoped_to_the_organization() -> None:
    first = _rel(confidence=0.4)
    again = _rel(confidence=0.9, properties={"anchor": "x"})
    other_org = _rel(organization_id=ORG_B)
    other_type = _rel(DocumentRelationType.VERSION_OF)
    assert first.relation_id == again.relation_id
    assert first.relation_id == relation_id_for(
        ORG_A, DocumentRelationType.SUPERSEDES, DOC_1, DOC_2
    )
    assert len({first.relation_id, other_org.relation_id, other_type.relation_id}) == 3
    assert uuid.UUID(first.relation_id).version == 5


def test_given_relation_id_is_replaced() -> None:
    assert _rel(relation_id="forged").relation_id != "forged"


def test_uuid_endpoints_are_stringified() -> None:
    rel = _rel(organization_id=uuid.UUID(ORG_A), from_id=uuid.UUID(DOC_1))
    assert rel.organization_id == ORG_A and rel.from_id == DOC_1


@pytest.mark.parametrize("t", sorted(SYMMETRIC_RELATION_TYPES))
def test_symmetric_relations_store_the_smaller_id_first(t: DocumentRelationType) -> None:
    forward = _rel(t, source=RelationSource.SIMILARITY)
    backward = _rel(t, from_id=DOC_2, to_id=DOC_1, source=RelationSource.SIMILARITY)
    assert (backward.from_id, backward.to_id) == (DOC_1, DOC_2)
    assert forward.relation_id == backward.relation_id


def test_directed_relations_keep_their_direction() -> None:
    backward = _rel(from_id=DOC_2, to_id=DOC_1)
    assert (backward.from_id, backward.to_id) == (DOC_2, DOC_1)
    assert backward.relation_id != _rel().relation_id


@pytest.mark.parametrize(
    "kw",
    [
        {"relation_type": DocumentRelationType.SIMILAR_TO, "to_id": DOC_1},
        {"to_id": DOC_1},
        {"relation_type": "DROP_ALL"},
        {"source": "guess"},
        {"confidence": 1.5},
        {"confidence": -0.1},
        {"organization_id": ""},
        {"from_id": "x" * 129},
        {"properties": {"Bad Key": 1}},
        {"properties": {"confidence": 0.1}},
        {"properties": {"organization_id": ORG_B}},
        {"properties": {"nested": {"a": 1}}},
        {"properties": {"items": [1, [2]]}},
        {"properties": {"items": [None]}},
        {"properties": {"items": list(range(33))}},
        {"properties": {"items": [1, "a"]}},
        {"properties": {"items": [True, 2.5]}},
        {"properties": {"items": [1, 2.5]}},
        {"properties": {"items": [True, 1]}},
        {"properties": {"text": "x" * 513}},
        {"properties": {"score": float("nan")}},
        {"properties": {"items": [float("inf")]}},
        {"properties": {f"k{i}": i for i in range(17)}},
    ],
)
def test_invalid_relations_are_rejected(kw: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _rel(**kw)


def test_errors_do_not_echo_property_values() -> None:
    with pytest.raises(ValidationError) as info:
        _rel(properties={"text": "private document text " * 40})
    assert "private document text" not in str(info.value.errors()[0]["msg"])


def test_valid_properties_and_mixed_endpoints() -> None:
    rel = _rel(
        DocumentRelationType.HAS_CHUNK,
        to_id=DOC_1,  # different labels: a chunk id may equal nothing else in the document
        properties={
            "page_number": 3,
            "flag": True,
            "score": 0.5,
            "ids": ["a", "b"],
            "x": None,
            "pages": [1, 2],
            "empty": [],
        },
    )
    assert rel.endpoint_labels == ("Document", "Chunk")
    params = rel.write_params(frozenset({"stale"}))
    assert params["properties"] == {
        "stale": None,
        "page_number": 3,
        "flag": True,
        "score": 0.5,
        "ids": ["a", "b"],
        "x": None,
        "pages": [1, 2],
        "empty": [],
    }
    assert params["source"] == "metadata" and params["relation_id"] == rel.relation_id


def test_relations_are_immutable() -> None:
    with pytest.raises(ValidationError):
        _rel().confidence = 0.1  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Cypher contract
# ---------------------------------------------------------------------------

_NODE = re.compile(r"(?:MERGE|MATCH) \((\w+):(\w+) \{([^}]*)\}\)")


@pytest.mark.parametrize("t", list(DocumentRelationType))
def test_every_statement_is_organization_scoped(t: DocumentRelationType) -> None:
    upsert = repo.upsert_relations_cypher(t)
    assert upsert.startswith("UNWIND $rows AS row")
    nodes = _NODE.findall(upsert)
    assert [label for _v, label, _k in nodes] == list(RELATION_ENDPOINTS[t])
    for _var, label, keys in nodes:
        assert keys == f"organization_id: $organization_id, {NODE_KEYS[label]}: row." + (
            "from_id" if _var == "a" else "to_id"
        )
    assert f"[r:{t.value} {{relation_id: row.relation_id}}]" in upsert
    assert "r.organization_id = $organization_id" in upsert
    assert ("b.source_document_id = row.from_id" in upsert) == (t is DocumentRelationType.HAS_CHUNK)
    for cypher in (repo.delete_relations_cypher(t), repo.relations_by_id_cypher(t)):
        assert f"[r:{t.value} {{relation_id:" in cypher
        assert "WHERE r.organization_id = $organization_id" in cypher
    assert "row.organization_id" not in upsert


def test_document_read_is_anchored_and_scoped() -> None:
    cypher = repo.DOCUMENT_RELATIONS_CYPHER
    assert cypher.startswith(
        "MATCH (d:Document {organization_id: $organization_id, document_id: $document_id})"
    )
    assert "r.organization_id = $organization_id" in cypher and "type(r) IN $types" in cypher


# ---------------------------------------------------------------------------
# Repository against the fake graph
# ---------------------------------------------------------------------------


def _upsert(rows: list[DocumentRelation], org: str = ORG_A) -> int:
    t = rows[0].relation_type
    return asyncio.run(
        DocumentRelationRepository().upsert_relations(
            organization_id=org, relation_type=t, rows=[r.write_params() for r in rows]
        )
    )


def test_upsert_batches_merge_and_rerun_does_not_duplicate(graph: FakeGraph) -> None:
    rows = [
        _rel(DocumentRelationType.HAS_CHUNK, to_id=f"chunk-{i}", properties={"chunk_index": i})
        for i in range(5)
    ]
    assert _upsert(rows) == 3  # batch size 2
    assert _upsert(rows) == 3
    assert len(graph.rels) == 5
    chunk = graph.nodes[("Chunk", ORG_A, "chunk-0")]
    assert chunk["source_document_id"] == DOC_1
    stored = graph.rels[rows[0].relation_id]["props"]
    assert stored["organization_id"] == ORG_A and stored["chunk_index"] == 0
    assert stored["created_at"] <= stored["updated_at"]


def test_upsert_removes_properties_set_to_null(graph: FakeGraph) -> None:
    _upsert([_rel(properties={"anchor": "a", "page_number": 1})])
    rel = _rel(properties={"anchor": "b"})
    asyncio.run(
        DocumentRelationRepository().upsert_relations(
            organization_id=ORG_A,
            relation_type=rel.relation_type,
            rows=[rel.write_params(frozenset({"page_number"}))],
        )
    )
    props = graph.rels[rel.relation_id]["props"]
    assert props["anchor"] == "b" and "page_number" not in props


def test_delete_is_scoped_to_the_organization(graph: FakeGraph) -> None:
    a, b = _rel(), _rel(organization_id=ORG_B)
    _upsert([a])
    _upsert([b], org=ORG_B)
    repository = DocumentRelationRepository()
    # Org A cannot delete org B's relation, even by naming its id.
    asyncio.run(
        repository.delete_relations(
            organization_id=ORG_A,
            relation_type=DocumentRelationType.SUPERSEDES,
            relation_ids=[b.relation_id, a.relation_id],
        )
    )
    assert list(graph.rels) == [b.relation_id]


def test_reads_are_scoped_to_the_organization(graph: FakeGraph) -> None:
    _upsert([_rel()])
    _upsert([_rel(organization_id=ORG_B)], org=ORG_B)
    repository = DocumentRelationRepository()
    types = [DocumentRelationType.SUPERSEDES]
    mine = asyncio.run(
        repository.list_document_relations(
            organization_id=ORG_A, document_id=DOC_1, relation_types=types
        )
    )
    assert mine is not None and len(mine) == 1
    assert mine[0].source == "metadata" and mine[0].confidence == 1.0
    assert mine[0].properties == {}
    other = _rel(organization_id=ORG_B).relation_id
    by_id = asyncio.run(
        repository.get_relations(
            organization_id=ORG_A, relation_ids={DocumentRelationType.SUPERSEDES: [other]}
        )
    )
    assert by_id == []
    assert graph.read_queries[0][1]["types"] == ["SUPERSEDES"]


def test_reads_without_types_or_ids_skip_the_graph(graph: FakeGraph) -> None:
    repository = DocumentRelationRepository()
    assert (
        asyncio.run(
            repository.list_document_relations(
                organization_id=ORG_A, document_id=DOC_1, relation_types=[]
            )
        )
        == []
    )
    assert (
        asyncio.run(
            repository.get_relations(
                organization_id=ORG_A, relation_ids={DocumentRelationType.CHILD_OF: []}
            )
        )
        == []
    )
    assert graph.reads == 0


def test_read_failure_returns_none_and_logs_no_driver_text(
    graph: FakeGraph, capsys: pytest.CaptureFixture[str]
) -> None:
    graph.fail_reads = True
    result = asyncio.run(
        DocumentRelationRepository().list_document_relations(
            organization_id=ORG_A,
            document_id=DOC_1,
            relation_types=[DocumentRelationType.SUPERSEDES],
        )
    )
    assert result is None
    captured = capsys.readouterr()
    assert "secret-host" not in captured.out + captured.err


def test_graph_disabled_is_a_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    repository = DocumentRelationRepository()
    assert repository.is_available() is False
    assert _upsert([_rel()]) == 0
    assert (
        asyncio.run(
            repository.list_document_relations(
                organization_id=ORG_A,
                document_id=DOC_1,
                relation_types=[DocumentRelationType.SUPERSEDES],
            )
        )
        == []
    )
    assert (
        asyncio.run(
            repository.get_relations(
                organization_id=ORG_A, relation_ids={DocumentRelationType.CHILD_OF: ["x"]}
            )
        )
        == []
    )
