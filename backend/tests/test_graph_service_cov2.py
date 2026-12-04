"""GraphService: repository delegation, explorer search, entity detail, stats, insights."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.domains.graph.repositories.document_graph_deletion import DocumentGraphDeletion
from app.domains.graph.services.graph_service import GraphService

ORG = uuid4()
ENT = uuid4()
DOC = uuid4()
RUN = uuid4()


@pytest.fixture
def svc() -> GraphService:
    service = GraphService()
    for attr in (
        "_entities",
        "_documents",
        "_relations",
        "_evidence",
        "_extraction_runs",
        "_graphrag",
    ):
        setattr(service, attr, SimpleNamespace())
    return service


def _mock(service: GraphService, attr: str, method: str, value: Any = None) -> AsyncMock:
    mock = AsyncMock(return_value=value)
    setattr(getattr(service, attr), method, mock)
    return mock


# (service method, repo attr, repo method, kwargs, repo kwargs when renamed, returned value)
_DELEGATIONS: list[tuple[str, str, str, dict[str, Any], dict[str, Any] | None]] = [
    (
        "upsert_entity",
        "_entities",
        "upsert_entity",
        {
            "organization_id": ORG,
            "entity_id": ENT,
            "entity_type": "Person",
            "canonical_name": "Ada",
            "workspace_id": "w",
            "external_source_id": "x",
            "normalized_name": "ada",
            "resolution_status": "resolved",
            "resolution_confidence": 0.9,
            "properties": {"a": 1},
        },
        None,
    ),
    ("get_entity", "_entities", "get_entity", {"organization_id": ORG, "entity_id": ENT}, None),
    (
        "list_entities",
        "_entities",
        "list_entities",
        {
            "organization_id": ORG,
            "workspace_id": "w",
            "entity_type": "Org",
            "skip": 2,
            "limit": 3,
        },
        None,
    ),
    (
        "delete_entity",
        "_entities",
        "delete_entity",
        {"organization_id": ORG, "entity_id": ENT},
        None,
    ),
    (
        "upsert_entity_alias",
        "_entities",
        "upsert_entity_alias",
        {
            "organization_id": ORG,
            "entity_id": ENT,
            "alias_id": "al",
            "alias_name": "A.",
            "source_document_id": DOC,
            "chunk_id": "c",
            "workspace_id": "w",
            "source_external_id": "e",
            "source_connector": "drive",
            "language": "en",
            "confidence": 0.5,
            "evidence_text": "ev",
            "properties": {"p": 1},
        },
        None,
    ),
    (
        "find_entity_resolution_candidates",
        "_entities",
        "find_entity_resolution_candidates",
        {
            "organization_id": ORG,
            "entity_type": "Person",
            "normalized_name": "ada",
            "aliases": ["a"],
            "source_external_id": "e",
            "limit": 4,
        },
        None,
    ),
    (
        "list_entity_aliases",
        "_entities",
        "list_entity_aliases",
        {"organization_id": ORG, "entity_id": ENT, "limit": 7},
        None,
    ),
    (
        "upsert_document_node",
        "_documents",
        "upsert_document_node",
        {
            "organization_id": ORG,
            "document_id": DOC,
            "workspace_id": "w",
            "title": "T",
            "source_chunk_id": "c",
            "properties": {"k": "v"},
        },
        None,
    ),
    (
        "get_document_node",
        "_documents",
        "get_document_node",
        {"organization_id": ORG, "document_id": DOC},
        None,
    ),
    (
        "delete_document_node",
        "_documents",
        "delete_document_node",
        {"organization_id": ORG, "document_id": DOC},
        None,
    ),
    (
        "create_relation",
        "_relations",
        "create_relation",
        {
            "organization_id": ORG,
            "from_entity_id": "a",
            "to_entity_id": "b",
            "rel_type": "WORKS_FOR",
            "properties": {"p": 1},
        },
        None,
    ),
    (
        "get_entity_relations",
        "_relations",
        "get_entity_relations",
        {
            "organization_id": ORG,
            "entity_id": ENT,
            "rel_type": "X",
            "direction": "in",
            "limit": 3,
        },
        None,
    ),
    (
        "delete_relation",
        "_relations",
        "delete_relation",
        {"organization_id": ORG, "from_entity_id": "a", "to_entity_id": "b", "rel_type": "X"},
        None,
    ),
    (
        "create_relation_with_evidence",
        "_relations",
        "create_relation_with_evidence",
        {
            "organization_id": ORG,
            "from_entity_id": "a",
            "to_entity_id": "b",
            "rel_type": "X",
            "relation_id": "r",
            "evidence_text": "e",
            "citation_text": "ct",
            "citation_reference": "cr",
            "chunk_id": "c",
            "source_document_id": DOC,
            "page_number": 3,
            "workspace_id": "w",
            "source_connector": "drive",
            "extraction_run_id": RUN,
            "confidence": 0.7,
            "initial_status": "verified",
        },
        None,
    ),
    (
        "count_document_relations",
        "_relations",
        "count_relations_for_document",
        {"organization_id": ORG, "document_id": DOC},
        None,
    ),
    (
        "list_relations",
        "_relations",
        "list_relations",
        {
            "organization_id": ORG,
            "status": "verified",
            "rel_type": "X",
            "workspace_id": "w",
            "min_confidence": 0.3,
            "skip": 1,
            "limit": 2,
        },
        None,
    ),
    (
        "get_relation",
        "_relations",
        "get_relation",
        {"organization_id": ORG, "relation_id": "r"},
        None,
    ),
    (
        "update_relation_status",
        "_relations",
        "update_relation_status",
        {"organization_id": ORG, "relation_id": "r", "status": "rejected"},
        None,
    ),
    (
        "delete_relation_by_id",
        "_relations",
        "delete_relation_by_id",
        {"organization_id": ORG, "relation_id": "r"},
        None,
    ),
    (
        "link_evidence",
        "_evidence",
        "link_evidence",
        {
            "organization_id": ORG,
            "entity_id": ENT,
            "chunk_id": "c",
            "source_document_id": DOC,
            "confidence": 0.8,
            "evidence_text": "e",
            "workspace_id": "w",
            "document_version_id": "v1",
            "page_number": 2,
            "source_connector": "drive",
            "external_url": "https://x",
            "extraction_run_id": RUN,
            "citation_text": "ct",
            "citation_reference": "cr",
        },
        None,
    ),
    (
        "get_entity_evidence",
        "_evidence",
        "get_entity_evidence",
        {"organization_id": ORG, "entity_id": ENT, "limit": 9},
        None,
    ),
    (
        "remove_chunk_evidence",
        "_evidence",
        "delete_evidence_for_chunk",
        {"organization_id": ORG, "chunk_id": "c"},
        None,
    ),
    (
        "get_document_provenance",
        "_evidence",
        "get_document_provenance",
        {"organization_id": ORG, "document_id": DOC, "limit": 5},
        None,
    ),
    (
        "start_extraction_run",
        "_extraction_runs",
        "create_extraction_run",
        {"organization_id": ORG, "document_id": DOC, "run_id": RUN, "strategy": "llm"},
        {
            "organization_id": ORG,
            "document_id": DOC,
            "run_id": RUN,
            "strategy": "llm",
            "status": "running",
        },
    ),
    (
        "finish_extraction_run",
        "_extraction_runs",
        "update_extraction_run",
        {
            "organization_id": ORG,
            "run_id": RUN,
            "status": "failed",
            "entity_count": 2,
            "error": "boom",
        },
        None,
    ),
    (
        "get_document_extraction_runs",
        "_extraction_runs",
        "get_extraction_runs",
        {"organization_id": ORG, "document_id": DOC, "limit": 4},
        None,
    ),
    (
        "find_related_entities",
        "_graphrag",
        "find_related_entities",
        {
            "organization_id": ORG,
            "entity_ids": ["a"],
            "depth": 3,
            "limit": 4,
            "relationship_types": ["X"],
            "allowed_document_ids": [DOC],
        },
        None,
    ),
    (
        "find_entities_by_name",
        "_graphrag",
        "find_entities_by_name",
        {
            "organization_id": ORG,
            "name_query": "ad",
            "entity_type": "Person",
            "limit": 3,
            "allowed_document_ids": None,
        },
        None,
    ),
    (
        "get_evidence_for_entities",
        "_graphrag",
        "get_evidence_for_entities",
        {
            "organization_id": ORG,
            "entity_ids": ["a"],
            "limit": 3,
            "document_ids": [DOC],
            "confidence_threshold": 0.4,
        },
        None,
    ),
]


@pytest.mark.parametrize(
    ("method", "attr", "repo_method", "kwargs", "expected"),
    _DELEGATIONS,
    ids=[row[0] for row in _DELEGATIONS],
)
async def test_wrapper_delegates_to_repository(
    svc: GraphService,
    method: str,
    attr: str,
    repo_method: str,
    kwargs: dict[str, Any],
    expected: dict[str, Any] | None,
) -> None:
    sentinel = object()
    mock = _mock(svc, attr, repo_method, sentinel)
    result = await getattr(svc, method)(**kwargs)
    mock.assert_awaited_once_with(**(expected or kwargs))
    # Value-returning wrappers hand the repository result back unchanged.
    assert result is sentinel or result is None


async def test_resolve_entity_builds_input_and_uses_entity_repository(svc: GraphService) -> None:
    resolver = AsyncMock(return_value="resolved")
    svc._entity_resolution.resolve_entity = resolver  # type: ignore[method-assign]
    result = await svc.resolve_entity(
        organization_id=ORG,
        entity_type="Person",
        canonical_name="Ada Lovelace",
        original_name="A. Lovelace",
        aliases=None,
        source_external_id="ext",
        source_connector="drive",
        language="en",
        embedding_similarity=0.8,
    )
    assert result == "resolved"
    input_ = resolver.await_args.kwargs["input_"]
    assert input_.organization_id == str(ORG) and input_.aliases == []
    assert input_.canonical_name == "Ada Lovelace" and input_.embedding_similarity == 0.8
    assert resolver.await_args.kwargs["repository"] is svc._entities


async def test_merge_and_split_decisions_use_deterministic_ids(svc: GraphService) -> None:
    merge = _mock(svc, "_entities", "record_entity_merge_decision")
    split = _mock(svc, "_entities", "record_entity_split_decision")
    sources = [uuid4(), uuid4()]
    kwargs = {"organization_id": ORG, "target_entity_id": ENT, "source_entity_ids": sources}

    merge_id = svc.build_entity_merge_decision_id(**kwargs)
    split_id = svc.build_entity_split_decision_id(**kwargs)
    assert merge_id == svc.build_entity_merge_decision_id(**kwargs)
    assert merge_id != split_id

    await svc.record_entity_merge_decision(**kwargs, reason="dup", reviewer_id="rev")
    await svc.record_entity_split_decision(**kwargs, reason="wrong", reviewer_id="rev")
    assert merge.await_args.kwargs["decision_id"] == merge_id
    assert merge.await_args.kwargs["reason"] == "dup"
    assert split.await_args.kwargs["decision_id"] == split_id
    assert split.await_args.kwargs["source_entity_ids"] == sources


# ── search_entities ───────────────────────────────────────────────────────────


def _candidate(eid: str, **extra: Any) -> dict[str, Any]:
    return {
        "entity_id": eid,
        "entity_type": "Person",
        "canonical_name": f"name-{eid}",
        "normalized_name": f"name-{eid}",
        "aliases": ["x"],
        "alias_count": 1,
        "resolution_confidence": None,
        **extra,
    }


async def test_search_entities_returns_empty_page_when_no_candidates(svc: GraphService) -> None:
    by_name = _mock(svc, "_graphrag", "find_entities_by_name", [])
    result = await svc.search_entities(
        organization_id=ORG, query="  ada ", source_document_id=DOC, source_connector=" drive "
    )
    assert by_name.await_args.kwargs["name_query"] == "ada"
    assert result["items"] == [] and result["total"] == 0
    assert result["source_document_id"] == str(DOC)
    assert result["source_connector"] == "drive"


async def test_search_entities_without_query_lists_entities_and_filters(
    svc: GraphService,
) -> None:
    list_entities = _mock(
        svc,
        "_entities",
        "list_entities",
        [
            _candidate("e1", resolution_confidence=0.2),
            _candidate("e2"),
            _candidate("e3"),
            _candidate(""),
        ],
    )
    _mock(
        svc,
        "_graphrag",
        "get_evidence_for_entities",
        [
            {
                "entity_id": "e1",
                "confidence": 0.9,
                "source_connector": "drive",
                "source_document_id": str(DOC),
            },
            {"entity_id": "e2", "confidence": 0.1, "source_connector": "box"},
            {"entity_id": "e2", "confidence": None, "source_connector": None},
        ],
    )
    relations = _mock(
        svc,
        "_relations",
        "list_relations",
        [
            {"from_entity_id": "e1", "to_entity_id": "e9"},
            {"from_entity_id": "e2", "to_entity_id": "e1"},
        ],
    )

    out = await svc.search_entities(
        organization_id=ORG,
        entity_type="Person",
        min_confidence=0.15,
        rel_type="WORKS_FOR",
        relationship_direction="out",
        skip=0,
        limit=10,
    )
    assert list_entities.await_args.kwargs["limit"] == 100
    assert relations.await_args.kwargs["rel_type"] == "WORKS_FOR"
    # e1 (conf 0.9) and e2 (conf 0.1 < 0.15) are in the out-set; e3 is not a relation source.
    assert [i["entity_id"] for i in out["items"]] == ["e1"]
    item = out["items"][0]
    assert item["confidence"] == 0.9 and item["evidence_count"] == 1
    assert item["related_document_count"] == 1 and item["aliases"] == ["x"]


async def test_search_entities_in_and_both_directions_and_document_filter(
    svc: GraphService,
) -> None:
    _mock(svc, "_entities", "list_entities", [_candidate("e1"), _candidate("e2")])
    _mock(
        svc,
        "_graphrag",
        "get_evidence_for_entities",
        [{"entity_id": "e1", "confidence": 0.5, "source_connector": "drive"}],
    )
    _mock(
        svc,
        "_relations",
        "list_relations",
        [{"from_entity_id": "e1", "to_entity_id": "e2"}],
    )
    incoming = await svc.search_entities(
        organization_id=ORG, relationship_direction="in", source_document_id=DOC
    )
    assert [i["entity_id"] for i in incoming["items"]] == []  # e2 has no evidence

    both = await svc.search_entities(
        organization_id=ORG, rel_type="X", source_connector="drive", skip=0, limit=1
    )
    assert [i["entity_id"] for i in both["items"]] == ["e1"]
    assert both["total"] == 1


async def test_search_entities_confidence_none_fails_min_confidence(svc: GraphService) -> None:
    _mock(svc, "_entities", "list_entities", [_candidate("e1")])
    _mock(svc, "_graphrag", "get_evidence_for_entities", [])
    out = await svc.search_entities(organization_id=ORG, min_confidence=0.1)
    assert out["items"] == [] and out["total"] == 0


# ── get_entity_detail ─────────────────────────────────────────────────────────


async def test_get_entity_detail_missing_entity(svc: GraphService) -> None:
    _mock(svc, "_entities", "get_entity", None)
    assert await svc.get_entity_detail(organization_id=ORG, entity_id=ENT) is None


async def test_get_entity_detail_aggregates_documents_and_related_entities(
    svc: GraphService,
) -> None:
    me, other, ghost = str(ENT), "e-other", "e-ghost"

    async def get_entity(*, organization_id: Any, entity_id: Any) -> dict | None:
        if str(entity_id) == ghost:
            return None
        return {
            "entity_type": "Person",
            "canonical_name": f"n-{entity_id}",
            "normalized_name": f"n-{entity_id}",
        }

    svc._entities.get_entity = get_entity  # type: ignore[attr-defined]
    _mock(svc, "_entities", "list_entity_aliases", [{"alias_name": "a"}])
    evidence = [
        {
            "source_document_id": "d1",
            "page_number": 2,
            "confidence": 0.4,
            "source_connector": "drive",
        },
        {"source_document_id": "d1", "page_number": 1, "confidence": 0.9, "source_connector": ""},
        {"source_document_id": "d2", "page_number": None, "confidence": None},
        {"source_document_id": None},
    ]
    _mock(svc, "_evidence", "get_entity_evidence", evidence)
    relations = [
        {"from_entity_id": me, "to_entity_id": other},
        {"from_entity_id": ghost, "to_entity_id": me},
        {"from_entity_id": "", "to_entity_id": ""},
    ]
    rel_mock = _mock(svc, "_relations", "get_entity_relations", relations)

    detail = await svc.get_entity_detail(
        organization_id=ORG,
        entity_id=ENT,
        rel_type="X",
        relationship_direction="both",
        limit=5,
    )
    assert detail is not None
    assert rel_mock.await_args.kwargs["limit"] == 10
    docs = detail["connected_documents"]
    assert [d["document_id"] for d in docs] == ["d1", "d2"]
    assert docs[0] == {
        "document_id": "d1",
        "page_numbers": [1, 2],
        "evidence_count": 2,
        "max_confidence": 0.9,
        "source_connectors": ["drive"],
    }
    connected = detail["connected_entities"]
    assert [c["entity_id"] for c in connected] == [other]
    assert connected[0]["relation_count"] == 1
    assert detail["summary"] == {
        "alias_count": 1,
        "evidence_count": 4,
        "relationship_count": 3,
        "connected_document_count": 2,
        "connected_entity_count": 1,
    }


# ── clear_document_graph_facts ────────────────────────────────────────────────


@pytest.mark.parametrize("delete_node", [False, True])
async def test_clear_document_graph_facts_reports_every_deletion(
    svc: GraphService, delete_node: bool
) -> None:
    _mock(svc, "_evidence", "delete_evidence_for_document", 3)
    _mock(svc, "_relations", "delete_relations_for_document", 2)
    _mock(svc, "_entities", "delete_aliases_for_document", 1)
    _mock(svc, "_evidence", "delete_orphan_chunks_for_document", 4)
    _mock(svc, "_entities", "delete_orphan_entities", 5)
    node = _mock(
        svc, "_documents", "delete_document_graph", DocumentGraphDeletion(document_node=True)
    )

    result = await svc.clear_document_graph_facts(
        organization_id=ORG,
        document_id=DOC,
        extraction_run_id=RUN,
        delete_document_node=delete_node,
    )
    expected: dict[str, Any] = {
        "evidence_deleted": 3,
        "relations_deleted": 2,
        "aliases_deleted": 1,
        "chunks_deleted": 4,
        "orphan_entities_deleted": 5,
        "document_node_deleted": delete_node,
    }
    if delete_node:
        expected.update(
            document_relations_deleted=0,
            extraction_runs_deleted=0,
            pruned_nodes=0,
            related_document_ids=[],
            document_graph_delete_failed=False,
        )
    assert result == expected
    assert node.await_count == (1 if delete_node else 0)


# ── insights ──────────────────────────────────────────────────────────────────


async def test_get_document_insights_aggregates_entities_runs_and_relations(
    svc: GraphService,
) -> None:
    async def search(**kwargs: Any) -> dict[str, Any]:
        assert kwargs["source_document_id"] == DOC and kwargs["limit"] == 3
        return {
            "total": 3,
            "items": [
                {"entity_type": "Person", "confidence": 0.5},
                {"entity_type": "Person", "confidence": 0.75},
                {"entity_type": None, "confidence": None},
            ],
        }

    svc.search_entities = search  # type: ignore[method-assign]
    _mock(svc, "_evidence", "get_document_provenance", [{"chunk_id": "c"}])
    _mock(svc, "_relations", "count_relations_for_document", 6)
    _mock(
        svc,
        "_extraction_runs",
        "get_extraction_runs",
        [{"updated_at": "2026-01-02", "created_at": "2026-01-01"}],
    )
    out = await svc.get_document_insights(
        organization_id=ORG, document_id=DOC, entity_limit=3, evidence_limit=1, run_limit=1
    )
    assert out["entity_count"] == 3 and out["relation_count"] == 6
    assert out["avg_confidence"] == 0.625
    assert out["entities_by_type"] == {"Person": 2, "Unknown": 1}
    assert out["last_run_at"] == "2026-01-02"
    assert out["recent_evidence"] == [{"chunk_id": "c"}]


async def test_get_document_insights_empty(svc: GraphService) -> None:
    async def search(**_: Any) -> dict[str, Any]:
        return {"total": None, "items": None}

    svc.search_entities = search  # type: ignore[method-assign]
    _mock(svc, "_evidence", "get_document_provenance", [])
    _mock(svc, "_relations", "count_relations_for_document", 0)
    _mock(svc, "_extraction_runs", "get_extraction_runs", [{}])
    out = await svc.get_document_insights(organization_id=ORG, document_id=DOC)
    assert out["entity_count"] == 0 and out["avg_confidence"] is None
    assert out["last_run_at"] is None and out["top_entities"] == []


# ── availability-gated explorer helpers ───────────────────────────────────────


async def test_stats_unavailable_returns_zero_payload(
    svc: GraphService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svc, "is_available", lambda: False)
    out = await svc.get_graph_stats(organization_id=str(ORG))
    assert out["graph_available"] is False and out["total_entities"] == 0


async def test_stats_aggregates_metrics_and_handles_errors(
    svc: GraphService, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.graph.repositories import metrics_repository

    monkeypatch.setattr(svc, "is_available", lambda: True)
    entity_metrics = SimpleNamespace(
        total_entities=5,
        avg_confidence=0.6,
        low_confidence_count=1,
        by_type=[SimpleNamespace(entity_type="Person", count=5, avg_confidence=0.6)],
    )
    monkeypatch.setattr(
        metrics_repository, "get_entity_metrics", AsyncMock(return_value=entity_metrics)
    )
    monkeypatch.setattr(
        metrics_repository,
        "get_relation_metrics",
        AsyncMock(return_value=SimpleNamespace(total_relations=8)),
    )
    out = await svc.get_graph_stats(organization_id=ORG)
    assert out == {
        "total_entities": 5,
        "total_relations": 8,
        "avg_confidence": 0.6,
        "low_confidence_count": 1,
        "entities_by_type": [{"entity_type": "Person", "count": 5, "avg_confidence": 0.6}],
        "graph_available": True,
    }

    monkeypatch.setattr(
        metrics_repository, "get_entity_metrics", AsyncMock(side_effect=RuntimeError("neo4j"))
    )
    failed = await svc.get_graph_stats(organization_id=str(ORG))
    assert failed["graph_available"] is False and failed["entities_by_type"] == []


async def test_list_user_relationships_paginates_and_hides_rejected(
    svc: GraphService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svc, "is_available", lambda: False)
    off = await svc.list_user_relationships(organization_id=ORG, skip=5, limit=2)
    assert off == {"items": [], "total": 0, "skip": 5, "limit": 2}

    monkeypatch.setattr(svc, "is_available", lambda: True)
    rows = [
        {"relation_id": "1", "status": "verified"},
        {"relation_id": "2", "status": "rejected"},
        {"relation_id": "3", "status": "unverified"},
    ]
    listing = _mock(svc, "_relations", "list_relations", rows)
    out = await svc.list_user_relationships(
        organization_id=ORG, rel_type="X", min_confidence=0.2, skip=1, limit=2
    )
    assert listing.await_args.kwargs["limit"] == 3
    assert out["has_more"] is True and out["total"] == 4
    assert [r["relation_id"] for r in out["items"]] == ["1"]

    listing.side_effect = RuntimeError("down")
    failed = await svc.list_user_relationships(organization_id=ORG)
    assert failed == {"items": [], "total": 0, "skip": 0, "limit": 25}


async def test_get_entity_neighbors_requires_graph(
    svc: GraphService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svc, "is_available", lambda: False)
    assert await svc.get_entity_neighbors(organization_id=ORG, entity_id=ENT) == []

    monkeypatch.setattr(svc, "is_available", lambda: True)
    related = _mock(svc, "_graphrag", "find_related_entities", [{"entity_id": "n"}])
    out = await svc.get_entity_neighbors(
        organization_id=ORG, entity_id=ENT, depth=1, limit=3, relationship_types=["X"]
    )
    assert out == [{"entity_id": "n"}]
    related.assert_awaited_once_with(
        organization_id=ORG, entity_ids=[ENT], depth=1, limit=3, relationship_types=["X"]
    )


def test_is_available_requires_flag_and_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import settings
    from app.domains.graph.services import graph_service

    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(graph_service, "get_driver", lambda: object())
    assert GraphService().is_available() is True
    monkeypatch.setattr(graph_service, "get_driver", lambda: None)
    assert GraphService().is_available() is False
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(graph_service, "get_driver", lambda: object())
    assert GraphService().is_available() is False
