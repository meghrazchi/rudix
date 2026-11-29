"""Coverage round 2: Neo4j graph repositories (disabled, failing and success paths).

Every case runs each repository call three times against a recording fake driver:
graph disabled (safe default, driver untouched), driver raising (safe default, error
swallowed) and driver answering (expected result, every Cypher call scoped to the org).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

import app.domains.graph.repositories._base as base_module
from app.core.config import settings
from app.domains.graph.repositories import metrics_repository as metrics
from app.domains.graph.repositories.document_repository import DocumentGraphRepository
from app.domains.graph.repositories.entity_repository import EntityRepository
from app.domains.graph.repositories.evidence_repository import EvidenceRepository
from app.domains.graph.repositories.extraction_run_repository import ExtractionRunRepository
from app.domains.graph.repositories.graphrag_repository import GraphRAGRepository
from app.domains.graph.repositories.relation_repository import RelationRepository

ORG = "00000000-0000-0000-0000-0000000c0002"
OTHER_ORG = "00000000-0000-0000-0000-0000000c0003"


class _Result:
    def __init__(self, records: list[Any]) -> None:
        self._records = records

    async def data(self) -> list[Any]:
        return self._records


class _Tx:
    def __init__(self, sink: list[tuple[str, dict[str, Any]]], records: list[Any]) -> None:
        self._sink = sink
        self._records = records

    async def run(self, cypher: str, **params: Any) -> _Result:
        self._sink.append((cypher, params))
        return _Result(self._records)


@dataclass
class _FakeGraph:
    records: list[Any] = field(default_factory=list)
    fail: bool = False
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    sessions_opened: int = 0

    def session(self, **_kwargs: Any) -> _FakeGraph:
        self.sessions_opened += 1
        return self

    async def __aenter__(self) -> _FakeGraph:
        return self

    async def __aexit__(self, *_exc: object) -> bool:
        return False

    async def run(self, cypher: str, **params: Any) -> _Result:
        if self.fail:
            raise RuntimeError("neo4j down")
        self.calls.append((cypher, params))
        return _Result(self.records)

    async def execute_write(self, fn: Callable[[Any], Awaitable[Any]]) -> Any:
        if self.fail:
            raise RuntimeError("neo4j down")
        return await fn(_Tx(self.calls, self.records))


def _install(monkeypatch: pytest.MonkeyPatch, graph: _FakeGraph | None, enabled: bool) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", enabled)
    monkeypatch.setattr(base_module, "get_driver", lambda: graph)


def _org_params(calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    out = []
    for _cypher, params in calls:
        for key in ("organization_id", "org"):
            if key in params:
                out.append(params[key])
    return out


@dataclass
class _Case:
    name: str
    call: Callable[[], Awaitable[Any]]
    default: Any
    records: list[Any]
    expected: Any
    scoped: bool = True


_ent = EntityRepository()
_rel = RelationRepository()
_evi = EvidenceRepository()
_doc = DocumentGraphRepository()
_run = ExtractionRunRepository()
_rag = GraphRAGRepository()
_ENTITY_ROW = {"entity_id": "e1", "canonical_name": "Acme"}

CASES: list[_Case] = [
    _Case(
        "entity.upsert",
        lambda: _ent.upsert_entity(
            organization_id=ORG,
            entity_id="e1",
            entity_type="Organization",
            canonical_name="Acme Corp",
            workspace_id="w1",
            properties={"aliases": ["ACME"], "language": "en"},
        ),
        None,
        [],
        None,
    ),
    _Case(
        "entity.get",
        lambda: _ent.get_entity(organization_id=ORG, entity_id="e1"),
        None,
        [{"entity": _ENTITY_ROW}],
        _ENTITY_ROW,
    ),
    _Case(
        "entity.list",
        lambda: _ent.list_entities(
            organization_id=ORG, workspace_id="w1", entity_type="Person", skip=2, limit=5
        ),
        [],
        [{"entity": _ENTITY_ROW}],
        [_ENTITY_ROW],
    ),
    _Case(
        "entity.delete",
        lambda: _ent.delete_entity(organization_id=ORG, entity_id="e1"),
        False,
        [{"cnt": 1}],
        True,
    ),
    _Case(
        "entity.delete_none",
        lambda: _ent.delete_entity(organization_id=ORG, entity_id="e1"),
        False,
        [],
        False,
    ),
    _Case(
        "entity.delete_aliases_run",
        lambda: _ent.delete_aliases_for_document(
            organization_id=ORG, document_id="d1", extraction_run_id="r1"
        ),
        0,
        [{"cnt": 3}],
        3,
    ),
    _Case(
        "entity.delete_aliases_no_run",
        lambda: _ent.delete_aliases_for_document(organization_id=ORG, document_id="d1"),
        0,
        [],
        0,
    ),
    _Case(
        "entity.delete_orphans",
        lambda: _ent.delete_orphan_entities(organization_id=ORG),
        0,
        [{"cnt": 2}],
        2,
    ),
    _Case(
        "entity.delete_orphans_empty",
        lambda: _ent.delete_orphan_entities(organization_id=ORG),
        0,
        [],
        0,
    ),
    _Case(
        "entity.alias_upsert",
        lambda: _ent.upsert_entity_alias(
            organization_id=ORG,
            entity_id="e1",
            alias_id="a1",
            alias_name="ACME",
            source_document_id="d1",
            chunk_id="c1",
            workspace_id="w1",
        ),
        None,
        [],
        None,
    ),
    _Case(
        "entity.candidates",
        lambda: _ent.find_entity_resolution_candidates(
            organization_id=ORG,
            entity_type="Organization",
            normalized_name="acme",
            aliases=["ACME Inc"],
            source_external_id="ext-1",
        ),
        [],
        [{"entity_id": "e1"}],
        [{"entity_id": "e1"}],
    ),
    _Case(
        "entity.aliases_list",
        lambda: _ent.list_entity_aliases(organization_id=ORG, entity_id="e1"),
        [],
        [{"alias_id": "a1"}],
        [{"alias_id": "a1"}],
    ),
    _Case(
        "entity.merge",
        lambda: _ent.record_entity_merge_decision(
            organization_id=ORG,
            decision_id="x1",
            target_entity_id="e1",
            source_entity_ids=["e2"],
        ),
        None,
        [],
        None,
    ),
    _Case(
        "entity.split",
        lambda: _ent.record_entity_split_decision(
            organization_id=ORG,
            decision_id="x2",
            target_entity_id="e1",
            source_entity_ids=["e2"],
        ),
        None,
        [],
        None,
    ),
    # relations
    _Case(
        "relation.create",
        lambda: _rel.create_relation(
            organization_id=ORG, from_entity_id="e1", to_entity_id="e2", rel_type="OWNS"
        ),
        None,
        [],
        None,
    ),
    _Case(
        "relation.create_with_evidence",
        lambda: _rel.create_relation_with_evidence(
            organization_id=ORG,
            from_entity_id="e1",
            to_entity_id="e2",
            rel_type="OWNS",
            relation_id="r1",
            evidence_text="Acme owns Beta",
            chunk_id="c1",
            source_document_id="d1",
            workspace_id="w1",
            extraction_run_id="run1",
        ),
        None,
        [],
        None,
    ),
    _Case(
        "relation.list",
        lambda: _rel.list_relations(
            organization_id=ORG,
            status="verified",
            rel_type="OWNS",
            workspace_id="w1",
            min_confidence=0.4,
        ),
        [],
        [{"relation_id": "r1"}],
        [{"relation_id": "r1"}],
    ),
    _Case(
        "relation.get",
        lambda: _rel.get_relation(organization_id=ORG, relation_id="r1"),
        None,
        [{"relation_id": "r1"}],
        {"relation_id": "r1"},
    ),
    _Case(
        "relation.get_missing",
        lambda: _rel.get_relation(organization_id=ORG, relation_id="r1"),
        None,
        [],
        None,
    ),
    _Case(
        "relation.update_status",
        lambda: _rel.update_relation_status(
            organization_id=ORG, relation_id="r1", status="verified"
        ),
        False,
        [{"cnt": 1}],
        True,
    ),
    _Case(
        "relation.update_status_missing",
        lambda: _rel.update_relation_status(
            organization_id=ORG, relation_id="r1", status="rejected"
        ),
        False,
        [],
        False,
    ),
    _Case(
        "relation.delete_by_id",
        lambda: _rel.delete_relation_by_id(organization_id=ORG, relation_id="r1"),
        False,
        [{"cnt": 1}],
        True,
    ),
    _Case(
        "relation.delete_by_id_missing",
        lambda: _rel.delete_relation_by_id(organization_id=ORG, relation_id="r1"),
        False,
        [],
        False,
    ),
    _Case(
        "relation.delete_for_document_run",
        lambda: _rel.delete_relations_for_document(
            organization_id=ORG, document_id="d1", extraction_run_id="run1"
        ),
        0,
        [{"cnt": 4}],
        4,
    ),
    _Case(
        "relation.delete_for_document",
        lambda: _rel.delete_relations_for_document(organization_id=ORG, document_id="d1"),
        0,
        [],
        0,
    ),
    _Case(
        "relation.entity_relations_both",
        lambda: _rel.get_entity_relations(
            organization_id=ORG,
            entity_id="e1",
            rel_type="OWNS",
            direction="both",
            exclude_statuses=["rejected"],
            min_confidence=0.3,
        ),
        [],
        [
            {
                "from_entity_id": "e1",
                "rel_type": "OWNS",
                "to_entity_id": "e2",
                "properties": {"relation_id": "r1"},
                "status": "verified",
            },
            {
                "from_entity_id": "e1",
                "rel_type": "OWNS",
                "to_entity_id": "e3",
                "properties": None,
            },
        ],
        [
            {
                "from_entity_id": "e1",
                "rel_type": "OWNS",
                "to_entity_id": "e2",
                "relation_id": None,
                "status": "verified",
                "confidence": None,
                "properties": {"relation_id": "r1"},
            },
            {
                "from_entity_id": "e1",
                "rel_type": "OWNS",
                "to_entity_id": "e3",
                "relation_id": None,
                "status": None,
                "confidence": None,
                "properties": {},
            },
        ],
    ),
    _Case(
        "relation.entity_relations_in",
        lambda: _rel.get_entity_relations(organization_id=ORG, entity_id="e1", direction="in"),
        [],
        [],
        [],
    ),
    _Case(
        "relation.count_for_document",
        lambda: _rel.count_relations_for_document(organization_id=ORG, document_id="d1"),
        0,
        [{"relation_count": 7}],
        7,
    ),
    _Case(
        "relation.count_for_document_empty",
        lambda: _rel.count_relations_for_document(organization_id=ORG, document_id="d1"),
        0,
        [],
        0,
    ),
    _Case(
        "relation.delete_pair",
        lambda: _rel.delete_relation(
            organization_id=ORG, from_entity_id="e1", to_entity_id="e2", rel_type="OWNS"
        ),
        False,
        [{"cnt": 1}],
        True,
    ),
    _Case(
        "relation.delete_pair_missing",
        lambda: _rel.delete_relation(
            organization_id=ORG, from_entity_id="e1", to_entity_id="e2", rel_type="OWNS"
        ),
        False,
        [],
        False,
    ),
    # evidence
    _Case(
        "evidence.link",
        lambda: _evi.link_evidence(
            organization_id=ORG,
            entity_id="e1",
            chunk_id="c1",
            source_document_id="d1",
            evidence_text="text",
            workspace_id="w1",
            extraction_run_id="run1",
        ),
        None,
        [],
        None,
    ),
    _Case(
        "evidence.entity",
        lambda: _evi.get_entity_evidence(organization_id=ORG, entity_id="e1"),
        [],
        [{"chunk_id": "c1"}],
        [{"chunk_id": "c1"}],
    ),
    _Case(
        "evidence.document_provenance",
        lambda: _evi.get_document_provenance(organization_id=ORG, document_id="d1"),
        [],
        [{"chunk_id": "c1"}],
        [{"chunk_id": "c1"}],
    ),
    _Case(
        "evidence.entities_for_documents",
        lambda: _evi.list_entities_for_documents(organization_id=ORG, document_ids=["d1", "d2"]),
        {},
        [
            {"document_id": "d1", "entity_id": "e1"},
            {"document_id": "d1", "entity_id": "e2"},
            {"document_id": "d2", "entity_id": "e3"},
        ],
        {"d1": ["e1", "e2"], "d2": ["e3"]},
    ),
    _Case(
        "evidence.delete_for_chunk",
        lambda: _evi.delete_evidence_for_chunk(organization_id=ORG, chunk_id="c1"),
        0,
        [{"cnt": 2}],
        2,
    ),
    _Case(
        "evidence.delete_for_chunk_empty",
        lambda: _evi.delete_evidence_for_chunk(organization_id=ORG, chunk_id="c1"),
        0,
        [],
        0,
    ),
    _Case(
        "evidence.delete_for_document_run",
        lambda: _evi.delete_evidence_for_document(
            organization_id=ORG, document_id="d1", extraction_run_id="run1"
        ),
        0,
        [{"cnt": 5}],
        5,
    ),
    _Case(
        "evidence.delete_for_document",
        lambda: _evi.delete_evidence_for_document(organization_id=ORG, document_id="d1"),
        0,
        [],
        0,
    ),
    _Case(
        "evidence.delete_orphan_chunks",
        lambda: _evi.delete_orphan_chunks_for_document(organization_id=ORG, document_id="d1"),
        0,
        [{"cnt": 6}],
        6,
    ),
    _Case(
        "evidence.delete_orphan_chunks_empty",
        lambda: _evi.delete_orphan_chunks_for_document(organization_id=ORG, document_id="d1"),
        0,
        [],
        0,
    ),
    # documents
    _Case(
        "document.upsert",
        lambda: _doc.upsert_document_node(
            organization_id=ORG,
            document_id="d1",
            workspace_id="w1",
            title="T",
            source_chunk_id="c1",
        ),
        None,
        [],
        None,
    ),
    _Case(
        "document.get",
        lambda: _doc.get_document_node(organization_id=ORG, document_id="d1"),
        None,
        [{"doc": {"document_id": "d1"}}],
        {"document_id": "d1"},
    ),
    _Case(
        "document.get_missing",
        lambda: _doc.get_document_node(organization_id=ORG, document_id="d1"),
        None,
        [],
        None,
    ),
    _Case(
        "document.delete",
        lambda: _doc.delete_document_node(organization_id=ORG, document_id="d1"),
        False,
        [{"cnt": 1}],
        True,
    ),
    _Case(
        "document.delete_missing",
        lambda: _doc.delete_document_node(organization_id=ORG, document_id="d1"),
        False,
        [],
        False,
    ),
    # extraction runs
    _Case(
        "run.create",
        lambda: _run.create_extraction_run(
            organization_id=ORG, document_id="d1", run_id="run1", strategy="llm"
        ),
        None,
        [],
        None,
    ),
    _Case(
        "run.update",
        lambda: _run.update_extraction_run(
            organization_id=ORG, run_id="run1", status="failed", entity_count=2, error="x"
        ),
        None,
        [],
        None,
    ),
    _Case(
        "run.list",
        lambda: _run.get_extraction_runs(organization_id=ORG, document_id="d1"),
        [],
        [{"run": {"run_id": "run1"}}],
        [{"run_id": "run1"}],
    ),
    # graphrag
    _Case(
        "graphrag.related",
        lambda: _rag.find_related_entities(
            organization_id=ORG,
            entity_ids=["e1"],
            depth=9,
            relationship_types=["OWNS", "EVIDENCE_FOR", "BOGUS"],
        ),
        [],
        [{"entity_id": "e2", "hops": 1}],
        [{"entity_id": "e2", "hops": 1}],
    ),
    _Case(
        "graphrag.by_name",
        lambda: _rag.find_entities_by_name(
            organization_id=ORG, name_query="Acme", entity_type="Organization"
        ),
        [],
        [{"entity_id": "e1"}],
        [{"entity_id": "e1"}],
    ),
    _Case(
        "graphrag.evidence",
        lambda: _rag.get_evidence_for_entities(
            organization_id=ORG,
            entity_ids=["e1"],
            document_ids=["d1"],
            confidence_threshold=0.5,
        ),
        [],
        [{"chunk_id": "c1"}],
        [{"chunk_id": "c1"}],
    ),
]


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
async def test_disabled_returns_default_without_touching_driver(
    case: _Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph = _FakeGraph(records=case.records)
    _install(monkeypatch, graph, enabled=False)
    assert await case.call() == case.default
    assert graph.sessions_opened == 0


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
async def test_driver_unavailable_returns_default(
    case: _Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, None, enabled=True)
    assert await case.call() == case.default


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
async def test_driver_errors_are_swallowed(case: _Case, monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _FakeGraph(records=case.records, fail=True)
    _install(monkeypatch, graph, enabled=True)
    assert await case.call() == case.default
    assert graph.sessions_opened == 1


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
async def test_success_returns_records_and_scopes_every_query_to_org(
    case: _Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph = _FakeGraph(records=case.records)
    _install(monkeypatch, graph, enabled=True)
    assert await case.call() == case.expected
    assert graph.calls, "expected a Cypher statement to be issued"
    scoped = _org_params(graph.calls)
    assert scoped and set(scoped) == {ORG}
    assert OTHER_ORG not in scoped


async def test_get_entity_missing_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _FakeGraph(records=[]), enabled=True)
    assert await _ent.get_entity(organization_id=ORG, entity_id="x") is None


async def test_list_entities_builds_filters_only_from_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _FakeGraph(records=[])
    _install(monkeypatch, graph, enabled=True)
    await _ent.list_entities(
        organization_id=ORG, workspace_id="w1", entity_type="x'; DROP", skip=1, limit=2
    )
    cypher, params = graph.calls[0]
    assert "e.workspace_id = $workspace_id" in cypher
    assert "e.entity_type = $entity_type" in cypher
    assert "DROP" not in cypher
    assert params["entity_type"] == "x'; DROP"
    assert params["organization_id"] == ORG


async def test_delete_aliases_with_run_id_filters_on_run(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _FakeGraph(records=[{"cnt": 1}])
    _install(monkeypatch, graph, enabled=True)
    await _ent.delete_aliases_for_document(
        organization_id=ORG, document_id="d1", extraction_run_id="r1"
    )
    cypher, params = graph.calls[0]
    assert "a.extraction_run_id = $extraction_run_id" in cypher
    assert params["extraction_run_id"] == "r1"


async def test_relation_create_rejects_unknown_type_before_any_io(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    with pytest.raises(ValueError, match="Unknown relationship type"):
        await _rel.create_relation_with_evidence(
            organization_id=ORG,
            from_entity_id="a",
            to_entity_id="b",
            rel_type="DROP_ALL",
            relation_id="r",
            evidence_text="e",
        )
    with pytest.raises(ValueError, match="Unknown relationship type"):
        await _rel.list_relations(organization_id=ORG, rel_type="NOPE")
    with pytest.raises(ValueError, match="Unknown relationship type"):
        await _rel.get_entity_relations(organization_id=ORG, entity_id="e", rel_type="NOPE")
    assert graph.sessions_opened == 0


async def test_relation_validation_of_status_and_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    with pytest.raises(ValueError, match="Unknown relation status"):
        await _rel.update_relation_status(organization_id=ORG, relation_id="r", status="bogus")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown relation status"):
        await _rel.list_relations(organization_id=ORG, status="bogus")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="requires at least one of"):
        await _rel.create_relation_with_evidence(
            organization_id=ORG,
            from_entity_id="a",
            to_entity_id="b",
            rel_type="OWNS",
            relation_id="r",
        )
    assert graph.sessions_opened == 0


async def test_relation_list_filters_are_parameterized(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    await _rel.list_relations(
        organization_id=ORG, status="verified", workspace_id="w", min_confidence=0.2
    )
    cypher, params = graph.calls[0]
    assert "r.status = $status" in cypher and "r.workspace_id = $workspace_id" in cypher
    assert "r.confidence >= $min_confidence" in cypher
    assert params["org"] == ORG and params["min_confidence"] == 0.2


async def test_entity_relations_direction_patterns(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    for direction, fragment in (("out", "-[r]->"), ("in", "<-[r]-"), ("both", "-[r]-(b")):
        await _rel.get_entity_relations(organization_id=ORG, entity_id="e", direction=direction)  # type: ignore[arg-type]
        assert fragment in graph.calls[-1][0]


async def test_evidence_requires_provenance_text(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    with pytest.raises(ValueError, match="provenance_required"):
        await _evi.link_evidence(
            organization_id=ORG, entity_id="e", chunk_id="c", source_document_id="d"
        )
    assert graph.sessions_opened == 0


async def test_evidence_entities_for_documents_empty_ids_short_circuits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    assert await _evi.list_entities_for_documents(organization_id=ORG, document_ids=[]) == {}
    assert graph.sessions_opened == 0


async def test_graphrag_clamps_depth_and_filters_relationship_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    await _rag.find_related_entities(
        organization_id=ORG,
        entity_ids=["e1"],
        depth=0,
        relationship_types=["OWNS", "EVIDENCE_FOR", "BOGUS"],
    )
    cypher, params = graph.calls[0]
    assert "[*1..1]" in cypher
    assert params["relationship_types"] == ["OWNS"]
    assert await _rag.get_evidence_for_entities(organization_id=ORG, entity_ids=[]) == []


async def test_extraction_run_update_passes_status_and_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _FakeGraph()
    _install(monkeypatch, graph, enabled=True)
    await _run.update_extraction_run(
        organization_id=ORG, run_id="run1", status="completed", entity_count=4
    )
    _cypher, params = graph.calls[0]
    assert params["status"] == "completed" and params["entity_count"] == 4


# ---------------------------------------------------------------------------
# metrics_repository
# ---------------------------------------------------------------------------

_FROM = datetime(2026, 1, 1, tzinfo=UTC)
_TO = datetime(2026, 1, 3, tzinfo=UTC)


class _FakeDb:
    def __init__(self, scalars: list[Any] | None = None, rows: list[Any] | None = None) -> None:
        self._scalars = scalars or []
        self._rows = rows or []

    async def execute(self, _stmt: Any) -> Any:
        return SimpleNamespace(
            scalars=lambda: SimpleNamespace(all=lambda: self._scalars),
            all=lambda: self._rows,
        )


async def test_entity_metrics_unavailable_and_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, None, enabled=True)
    out = await metrics.get_entity_metrics(organization_id=ORG)  # type: ignore[arg-type]
    assert out.telemetry_missing and out.total_entities == 0
    _install(monkeypatch, _FakeGraph(fail=True), enabled=True)
    out = await metrics.get_entity_metrics(organization_id=ORG)  # type: ignore[arg-type]
    assert out.telemetry_missing and out.by_type == []


async def test_entity_metrics_aggregates_types(monkeypatch: pytest.MonkeyPatch) -> None:
    records = [
        {"entity_type": "Person", "cnt": 3, "avg_conf": 0.9, "low_conf_cnt": 1},
        {"entity_type": None, "cnt": 1, "avg_conf": None, "low_conf_cnt": 0},
    ]
    _install(monkeypatch, _FakeGraph(records=records), enabled=True)
    out = await metrics.get_entity_metrics(organization_id=ORG)  # type: ignore[arg-type]
    assert out.total_entities == 4 and out.low_confidence_count == 1
    assert [t.entity_type for t in out.by_type] == ["Person", "unknown"]
    assert out.by_type[1].avg_confidence is None
    assert out.avg_confidence == pytest.approx(0.675)
    assert out.telemetry_missing is False


async def test_entity_metrics_empty_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, _FakeGraph(records=[]), enabled=True)
    out = await metrics.get_entity_metrics(organization_id=ORG)  # type: ignore[arg-type]
    assert out.total_entities == 0 and out.avg_confidence is None and out.telemetry_missing


async def test_relation_metrics_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, None, enabled=True)
    assert (await metrics.get_relation_metrics(organization_id=ORG)).telemetry_missing  # type: ignore[arg-type]
    _install(monkeypatch, _FakeGraph(fail=True), enabled=True)
    assert (await metrics.get_relation_metrics(organization_id=ORG)).telemetry_missing  # type: ignore[arg-type]
    _install(monkeypatch, _FakeGraph(records=[]), enabled=True)
    assert (await metrics.get_relation_metrics(organization_id=ORG)).telemetry_missing  # type: ignore[arg-type]
    row = {"total": 5, "avg_conf": 0.8, "low_conf_cnt": 2}
    _install(monkeypatch, _FakeGraph(records=[row]), enabled=True)
    out = await metrics.get_relation_metrics(organization_id=ORG)  # type: ignore[arg-type]
    assert (out.total_relations, out.avg_confidence, out.low_confidence_count) == (5, 0.8, 2)
    assert out.telemetry_missing is False
    row0 = {"total": 0, "avg_conf": None, "low_conf_cnt": 0}
    _install(monkeypatch, _FakeGraph(records=[row0]), enabled=True)
    out = await metrics.get_relation_metrics(organization_id=ORG)  # type: ignore[arg-type]
    assert out.avg_confidence is None and out.telemetry_missing


async def test_trend_metrics_skips_malformed_rows_and_buckets_days() -> None:
    day1 = datetime(2026, 1, 1, 9, tzinfo=UTC)
    enabled = {"graph_context_enabled": True}
    db_rows = [
        ("not-a-datetime", "completed"),
        (day1, "completed"),
        (day1, "failed"),
    ]
    query_rows = [
        ("bad", enabled),
        (day1, "not-a-dict"),
        (day1, {"graph_context_enabled": False}),
        (
            day1,
            {
                **enabled,
                "graph_context_unavailable": True,
                "graph_context_used": False,
                "latency_ms": 100,
            },
        ),
    ]

    class _Db:
        def __init__(self) -> None:
            self.n = 0

        async def execute(self, _stmt: Any) -> Any:
            self.n += 1
            rows = db_rows if self.n == 1 else query_rows
            return SimpleNamespace(all=lambda: rows)

    points = await metrics.get_trend_metrics(
        _Db(),  # type: ignore[arg-type]
        organization_id=ORG,  # type: ignore[arg-type]
        from_dt=_FROM,
        to_dt=_TO,
    )
    assert [p.day.isoformat() for p in points] == ["2026-01-01", "2026-01-02", "2026-01-03"]
    first = points[0]
    assert first.extraction_runs == 2 and first.extraction_failure_rate == 0.5
    assert first.graphrag_queries == 1 and first.graphrag_failure_rate == 1.0
    assert first.fallback_rate == 1.0 and first.avg_latency_ms == 100.0
    assert first.cypher_failures == 1
    assert points[1].graphrag_queries == 0 and points[1].avg_latency_ms is None


async def test_extraction_and_query_metrics_with_fake_db() -> None:
    db = _FakeDb(scalars=["completed", "failed", "pending"])
    out = await metrics.get_extraction_metrics(
        db,  # type: ignore[arg-type]
        organization_id=ORG,  # type: ignore[arg-type]
        from_dt=_FROM,
        to_dt=_TO,
    )
    assert out.total_runs == 3 and out.success_rate == 0.5
    rows = [
        SimpleNamespace(metadata_json={"graph_context_enabled": True, "latency_ms": 10}),
        SimpleNamespace(metadata_json={"graph_context_enabled": True, "latency_ms": 30}),
        SimpleNamespace(metadata_json=None),
    ]
    q = await metrics.get_query_metrics(
        _FakeDb(scalars=rows),  # type: ignore[arg-type]
        organization_id=ORG,  # type: ignore[arg-type]
        from_dt=_FROM,
        to_dt=_TO,
    )
    assert q.graphrag_queries == 2 and q.avg_latency_ms == 20.0
    assert q.p95_latency_ms == pytest.approx(29.0)


def test_percentile_empty_and_single() -> None:
    assert metrics._percentile([], 0.95) is None
    assert metrics._percentile([5.0], 0.95) == 5.0
