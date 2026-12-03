"""GraphRAG entity reads respect document permissions; seed lookup uses full-text (R14-07).

Before 1.4.0 the entity lookups and the multi-hop traversal were filtered by organization
only, so entity names supported only by unreadable documents could surface. These tests
pin the readable-document predicate in every entity read, the full-text seed lookup with
its ``CONTAINS`` fallback, and the retrieval service passing the caller's readable set.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.core.config import settings
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalService
from app.domains.graph.repositories import _base as base_module
from app.domains.graph.repositories import graphrag_repository as rag_module
from app.domains.graph.repositories.graphrag_repository import (
    CONTAINS_ENTITY_LOOKUP_CYPHER,
    FULLTEXT_ENTITY_LOOKUP_CYPHER,
    GraphRAGRepository,
    fulltext_query,
)

ORG = "11111111-1111-1111-1111-111111111111"
READABLE = "doc-readable"
rag = GraphRAGRepository()


class _Result:
    def __init__(self, records: list[dict[str, Any]]) -> None:
        self._records = records

    async def data(self) -> list[dict[str, Any]]:
        return self._records


@dataclass
class _Graph:
    records: list[dict[str, Any]] = field(default_factory=list)
    fail_calls: set[int] = field(default_factory=set)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    sessions: int = 0

    def session(self, **_: Any) -> _Graph:
        self.sessions += 1
        return self

    async def __aenter__(self) -> _Graph:
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    async def run(self, cypher: str, **params: Any) -> _Result:
        index = len(self.calls)
        self.calls.append((cypher, params))
        if index in self.fail_calls:
            raise RuntimeError("bolt://secret-host:7687 no such index entity_name_ft")
        return _Result(self.records)


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> _Graph:
    fake = _Graph(records=[{"entity_id": "e1", "canonical_name": "Acme", "aliases": []}])
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "graph_entity_lookup_mode", "fulltext")
    monkeypatch.setattr(base_module, "get_driver", lambda: fake)
    return fake


def test_fulltext_query_requires_every_term_as_a_prefix() -> None:
    assert fulltext_query("Acme Corp (EU)!") == "+acme* +corp* +eu*"
    assert fulltext_query("  ¡¿?! ") == ""
    assert fulltext_query("a b c d e f g h i j") == "+a* +b* +c* +d* +e* +f* +g* +h*"
    # User text can never inject Lucene syntax: only word characters survive.
    assert fulltext_query('x OR y:"z" AND -w~2') == "+x* +or* +y* +z* +and* +w* +2*"


async def test_seed_lookup_uses_the_fulltext_index_with_org_and_permission_filters(
    graph: _Graph,
) -> None:
    rows = await rag.find_entities_by_name(
        organization_id=ORG, name_query="Acme Corp", limit=3, allowed_document_ids=[READABLE]
    )
    assert rows == graph.records
    cypher, params = graph.calls[0]
    assert cypher == FULLTEXT_ENTITY_LOOKUP_CYPHER
    assert "db.index.fulltext.queryNodes('entity_name_ft'" in cypher
    assert "WHERE node.organization_id = $organization_id" in cypher
    assert "-[:EVIDENCE_FOR]->(e)" in cypher and "rc.source_document_id IN" in cypher
    assert "a.source_document_id IN $allowed_document_ids" in cypher
    assert params["search"] == "+acme* +corp*"
    assert params["organization_id"] == ORG
    assert params["allowed_document_ids"] == [READABLE]
    assert params["candidate_limit"] == rag_module.FULLTEXT_CANDIDATE_LIMIT


async def test_failed_fulltext_query_falls_back_to_contains_in_the_same_session(
    graph: _Graph, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(rag_module.logger, "warning", lambda e, **kw: logged.append((e, kw)))
    graph.fail_calls = {0}

    rows = await rag.find_entities_by_name(organization_id=ORG, name_query="Acme")

    assert rows == graph.records and graph.sessions == 1
    assert [c for c, _ in graph.calls] == [
        FULLTEXT_ENTITY_LOOKUP_CYPHER,
        CONTAINS_ENTITY_LOOKUP_CYPHER,
    ]
    assert graph.calls[1][1]["allowed_document_ids"] is None
    assert logged == [
        ("graph.graphrag.fulltext_fallback", {"organization_id": ORG, "error": "RuntimeError"})
    ]


async def test_contains_mode_and_termless_names_skip_the_index(
    graph: _Graph, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rag.find_entities_by_name(organization_id=ORG, name_query="?!")
    monkeypatch.setattr(settings, "graph_entity_lookup_mode", "contains")
    await rag.find_entities_by_name(organization_id=ORG, name_query="Acme", entity_type="Vendor")
    assert [c for c, _ in graph.calls] == [CONTAINS_ENTITY_LOOKUP_CYPHER] * 2
    assert graph.calls[1][1]["entity_type"] == "Vendor"
    assert "-[:EVIDENCE_FOR]->(e)" in CONTAINS_ENTITY_LOOKUP_CYPHER
    assert "m.source_document_id IN $allowed_document_ids" in CONTAINS_ENTITY_LOOKUP_CYPHER


async def test_errors_are_logged_without_the_message(
    graph: _Graph, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(rag_module.logger, "warning", lambda e, **kw: logged.append(kw))
    graph.fail_calls = {0, 1, 2}
    assert await rag.find_entities_by_name(organization_id=ORG, name_query="Acme") == []
    assert await rag.find_related_entities(organization_id=ORG, entity_ids=["e1"]) == []
    assert "secret-host" not in repr(logged)
    assert all(set(entry) == {"organization_id", "error"} for entry in logged)


@pytest.mark.isolation
async def test_nothing_readable_means_no_entity_query(graph: _Graph) -> None:
    assert (
        await rag.find_entities_by_name(
            organization_id=ORG, name_query="Acme", allowed_document_ids=[]
        )
        == []
    )
    assert (
        await rag.find_related_entities(
            organization_id=ORG, entity_ids=["e1"], allowed_document_ids=[]
        )
        == []
    )
    assert graph.calls == []


@pytest.mark.isolation
async def test_related_entities_need_evidence_in_a_readable_document(graph: _Graph) -> None:
    await rag.find_related_entities(
        organization_id=ORG,
        entity_ids=["e1"],
        relationship_types=["OWNS"],
        allowed_document_ids=[READABLE, READABLE],
    )
    cypher, params = graph.calls[0]
    assert params["allowed_document_ids"] == [READABLE]
    assert "-[:EVIDENCE_FOR]->(related)" in cypher
    # One WHERE clause: the relationship-type filter joins it with AND (before R14-07 a
    # second WHERE made the query invalid whenever an allowlist was set).
    traversal = cypher.split("MATCH p =", 1)[1].split("WITH related", 1)[0]
    clauses = [line.strip() for line in traversal.splitlines()]
    assert len([line for line in clauses if line.startswith("WHERE")]) == 1
    assert "AND ALL(rel IN relationships(p)" in traversal


# --- GraphRetrievalService --------------------------------------------------------


@dataclass
class _GraphService:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def is_available(self) -> bool:
        return True

    async def find_entities_by_name(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(("by_name", kwargs))
        return [{"entity_id": str(uuid4()), "canonical_name": "Acme"}]

    async def find_related_entities(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(("related", kwargs))
        return []

    async def get_evidence_for_entities(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(("evidence", kwargs))
        return []


async def test_retrieval_passes_the_readable_documents_to_every_entity_read() -> None:
    graph_service = _GraphService()
    service = GraphRetrievalService(graph_service)  # type: ignore[arg-type]
    allowed: list[UUID] = [uuid4()]

    result = await service.expand(
        session=None,  # type: ignore[arg-type]
        organization_id=uuid4(),
        question="Who owns Acme?",
        allowed_document_ids=allowed,
        graph_enabled=True,
    )

    assert result.graph_context_reason == "no_graph_chunks"
    kinds = {kind: kwargs for kind, kwargs in graph_service.calls}
    assert kinds["by_name"]["allowed_document_ids"] == allowed
    assert kinds["related"]["allowed_document_ids"] == allowed
    assert kinds["evidence"]["document_ids"] == allowed


@pytest.mark.isolation
async def test_retrieval_with_no_readable_document_looks_nothing_up() -> None:
    graph_service = _GraphService()
    service = GraphRetrievalService(graph_service)  # type: ignore[arg-type]
    result = await service.expand(
        session=None,  # type: ignore[arg-type]
        organization_id=uuid4(),
        question="Who owns Acme?",
        allowed_document_ids=[],
        graph_enabled=True,
    )
    assert result.graph_context_reason == "no_readable_documents"
    assert result.graph_context_used is False and graph_service.calls == []
