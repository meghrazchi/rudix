"""Graph consistency check (R14-01): repository, script, and the graph health endpoint.

No Neo4j: a fake driver holds a seeded in-memory graph and answers each consistency query
(recognised by the exact Cypher the repository generates) by computing the same count in
Python, honouring the ``$organization_id`` scope the query was built with.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from neo4j import Query  # type: ignore[import-untyped]

import app.clients.neo4j_client as neo4j_module
from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.graph.repositories import consistency_repository as repo
from app.domains.graph.schema import NODE_KEYS
from app.domains.graph.schemas.consistency import GraphConsistencyReport
from app.main import app
from scripts import check_graph_consistency as script

ORG_A = "11111111-1111-1111-1111-111111111111"
ORG_B = "22222222-2222-2222-2222-222222222222"

# ---------------------------------------------------------------------------
# Seeded fake graph
# ---------------------------------------------------------------------------


@dataclass
class _Node:
    label: str
    props: dict[str, Any]


@dataclass
class _Edge:
    type: str
    start: int
    end: int
    props: dict[str, Any] = field(default_factory=dict)


@dataclass
class _SeededGraph:
    nodes: list[_Node] = field(default_factory=list)
    edges: list[_Edge] = field(default_factory=list)
    fail: bool = False
    queries: list[tuple[str, str | None]] = field(default_factory=list)
    timeouts: list[float | None] = field(default_factory=list)

    def add(self, label: str, **props: Any) -> int:
        self.nodes.append(_Node(label, props))
        return len(self.nodes) - 1

    def link(self, rel_type: str, start: int, end: int, **props: Any) -> None:
        self.edges.append(_Edge(rel_type, start, end, props))

    def session(self, **_: Any) -> _Session:
        return _Session(self)

    # --- the counts each query computes ---------------------------------

    def _in_scope(self, node: _Node, org: str | None) -> bool:
        return org is None or node.props.get("organization_id") == org

    def answer(self, cypher: str, org: str | None) -> int:
        scoped = org is not None
        for label, key in NODE_KEYS.items():
            if cypher == repo.duplicate_key_cypher(label, key, scoped=scoped):
                counts = Counter(
                    (n.props.get("organization_id"), n.props[key])
                    for n in self.nodes
                    if n.label == label and key in n.props and self._in_scope(n, org)
                )
                return sum(1 for copies in counts.values() if copies > 1)
        orphans = repo.orphan_cyphers(scoped=scoped)
        if cypher == orphans["chunks_without_document"]:
            documents = {
                (n.props["organization_id"], n.props["document_id"])
                for n in self.nodes
                if n.label == "Document"
            }
            return sum(
                1
                for n in self.nodes
                if n.label == "Chunk"
                and self._in_scope(n, org)
                and n.props.get("source_document_id") is not None
                and (n.props["organization_id"], n.props["source_document_id"]) not in documents
            )
        if cypher == orphans["aliases_without_entity"]:
            owned = {
                e.end
                for e in self.edges
                if e.type == "HAS_ALIAS" and self.nodes[e.start].label == "Entity"
            }
            return sum(
                1
                for i, n in enumerate(self.nodes)
                if n.label == "EntityAlias" and self._in_scope(n, org) and i not in owned
            )
        if cypher == orphans["chunks_without_edges"]:
            linked = {e.start for e in self.edges} | {e.end for e in self.edges}
            return sum(
                1
                for i, n in enumerate(self.nodes)
                if n.label == "Chunk" and self._in_scope(n, org) and i not in linked
            )
        if cypher == repo.cross_organization_cypher(scoped=scoped):
            total = 0
            for e in self.edges:
                start, end = self.nodes[e.start], self.nodes[e.end]
                a = start.props.get("organization_id")
                b = end.props.get("organization_id")
                r = e.props.get("organization_id")
                if not scoped:
                    total += a != b or (r is not None and r != a)
                    continue
                # Scoped: anchored on the organization's keyed nodes, either direction.
                anchors = [
                    (n, other)
                    for n, other in ((start, b), (end, a))
                    if n.label in NODE_KEYS and n.props.get("organization_id") == org
                ]
                total += any(other != org or (r is not None and r != org) for _, other in anchors)
            return total
        raise AssertionError(f"unexpected query: {cypher[:80]}")


class _Result:
    def __init__(self, total: int | None) -> None:
        self.total = total

    async def data(self) -> list[dict[str, Any]]:
        return [] if self.total is None else [{"total": self.total}]


class _Session:
    def __init__(self, graph: _SeededGraph) -> None:
        self.graph = graph

    async def __aenter__(self) -> _Session:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def run(self, query: Query, *, organization_id: str | None) -> _Result:
        if self.graph.fail:
            raise RuntimeError("bolt://neo4j:secret@db refused")
        self.graph.timeouts.append(query.timeout)
        self.graph.queries.append((query.text, organization_id))
        return _Result(self.graph.answer(query.text, organization_id))


def _clean_org(graph: _SeededGraph, org: str, suffix: str) -> None:
    document = graph.add("Document", organization_id=org, document_id=f"doc-{suffix}")
    chunk = graph.add(
        "Chunk", organization_id=org, chunk_id=f"chunk-{suffix}", source_document_id=f"doc-{suffix}"
    )
    entity = graph.add("Entity", organization_id=org, entity_id=f"entity-{suffix}")
    alias = graph.add("EntityAlias", organization_id=org, alias_id=f"alias-{suffix}")
    graph.link("HAS_CHUNK", document, chunk, organization_id=org)
    graph.link("EVIDENCE_FOR", chunk, entity, organization_id=org)
    graph.link("HAS_ALIAS", entity, alias, organization_id=org)
    graph.link("MENTIONS", chunk, alias, organization_id=org)


def _broken_org_a(graph: _SeededGraph) -> None:
    """Org A: one duplicate Document key, three orphans, one cross-organization edge."""
    graph.add("Document", organization_id=ORG_A, document_id="doc-a")  # duplicate key
    graph.add("EntityAlias", organization_id=ORG_A, alias_id="alias-lost")  # no HAS_ALIAS
    graph.add(
        "Chunk", organization_id=ORG_A, chunk_id="chunk-lost", source_document_id="doc-missing"
    )  # no document, no edges
    graph.link("SIMILAR_TO", 0, 4)  # org A document -> org B document


@pytest.fixture
def seeded(monkeypatch: pytest.MonkeyPatch) -> _SeededGraph:
    graph = _SeededGraph()
    _clean_org(graph, ORG_A, "a")  # nodes 0-3
    _clean_org(graph, ORG_B, "b")  # nodes 4-7
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", graph)
    return graph


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------


async def test_clean_seeded_graph_is_consistent(seeded: _SeededGraph) -> None:
    report = await repo.check_graph_consistency()
    assert report.checked and report.consistent
    assert set(report.duplicate_keys) == set(NODE_KEYS)
    assert not any(report.duplicate_keys.values())
    assert report.orphans == {
        "chunks_without_document": 0,
        "aliases_without_entity": 0,
        "chunks_without_edges": 0,
    }
    assert report.organization_id is None
    assert {org for _, org in seeded.queries} == {None}


async def test_seeded_problems_are_reported(seeded: _SeededGraph) -> None:
    _broken_org_a(seeded)
    report = await repo.check_graph_consistency()
    assert not report.consistent
    assert report.duplicate_keys["Document"] == 1
    assert report.orphans == {
        "chunks_without_document": 1,
        "aliases_without_entity": 1,
        "chunks_without_edges": 1,
    }
    assert report.cross_organization_edges == 1


@pytest.mark.isolation
async def test_organization_scope_reports_only_that_organization(seeded: _SeededGraph) -> None:
    _broken_org_a(seeded)
    report_a = await repo.check_graph_consistency(ORG_A)
    report_b = await repo.check_graph_consistency(ORG_B)

    assert report_a.organization_id == ORG_A
    assert report_a.duplicate_keys["Document"] == 1
    assert sum(report_a.orphans.values()) == 3
    # Org B sees none of org A's duplicates or orphans; only the edge that touches it.
    assert not any(report_b.duplicate_keys.values())
    assert not any(report_b.orphans.values())
    assert report_b.cross_organization_edges == 1
    assert {org for _, org in seeded.queries} == {ORG_A, ORG_B}


async def test_same_key_in_two_organizations_is_not_a_duplicate(seeded: _SeededGraph) -> None:
    seeded.add("Document", organization_id=ORG_B, document_id="doc-a")
    seeded.add("Chunk", organization_id=ORG_B, chunk_id="chunk-x", source_document_id="doc-a")
    seeded.link("HAS_CHUNK", 8, 9, organization_id=ORG_B)
    report = await repo.check_graph_consistency()
    assert report.consistent


async def test_relationship_with_wrong_organization_is_reported(seeded: _SeededGraph) -> None:
    seeded.link("RELATES_TO", 2, 2, organization_id=ORG_B)  # org A entity, org B edge
    report = await repo.check_graph_consistency(ORG_A)
    assert report.cross_organization_edges == 1


async def test_empty_result_counts_as_zero(
    seeded: _SeededGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _no_rows(self: _Session, query: Query, *, organization_id: str | None) -> _Result:
        return _Result(None)

    monkeypatch.setattr(_Session, "run", _no_rows)
    report = await repo.check_graph_consistency(ORG_A)
    assert report.consistent


async def test_graph_unavailable_is_not_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    report = await repo.check_graph_consistency(ORG_A)
    assert (report.checked, report.consistent, report.detail) == (
        False,
        False,
        "graph_unavailable",
    )


async def test_query_failure_returns_a_safe_report(
    seeded: _SeededGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    warnings: list[dict[str, Any]] = []
    monkeypatch.setattr(repo.logger, "warning", lambda _event, **kw: warnings.append(kw))
    seeded.fail = True
    report = await repo.check_graph_consistency(ORG_A)
    assert (report.checked, report.detail) == (False, "consistency_query_failed")
    dumped = json.dumps(report.model_dump())
    assert "secret" not in dumped and "bolt" not in dumped
    assert warnings == [{"organization_id": ORG_A, "error": "RuntimeError"}]


async def test_every_count_carries_the_server_side_timeout(
    seeded: _SeededGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "neo4j_query_timeout_seconds", 7.5)
    await repo.check_graph_consistency(ORG_A)
    assert seeded.timeouts and set(seeded.timeouts) == {7.5}


async def test_slow_result_streaming_is_bounded_by_the_timeout(
    seeded: _SeededGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _SlowResult(_Result):
        async def data(self) -> list[dict[str, Any]]:
            await asyncio.sleep(5)
            return []

    async def _slow(self: _Session, query: Query, *, organization_id: str | None) -> _Result:
        return _SlowResult(0)

    monkeypatch.setattr(_Session, "run", _slow)
    monkeypatch.setattr(settings, "neo4j_query_timeout_seconds", 0.01)
    report = await repo.check_graph_consistency(ORG_A)
    assert (report.checked, report.detail) == (False, "consistency_query_failed")


def test_scoped_cross_organization_query_is_anchored_on_keyed_labels() -> None:
    scoped = repo.cross_organization_cypher(scoped=True)
    assert "MATCH (a)-[r]->(b)" not in scoped
    for label in NODE_KEYS:
        assert f"MATCH (a:{label} {{organization_id: $organization_id}})-[r]-(b)" in scoped
    assert scoped.count("UNION") == len(NODE_KEYS) - 1
    assert "count(DISTINCT r)" in scoped
    assert repo.cross_organization_cypher(scoped=False).startswith("MATCH (a)-[r]->(b)")


async def test_scoped_cross_organization_edge_found_from_either_end(
    seeded: _SeededGraph,
) -> None:
    seeded.link("RELATED_TO", 4, 1)  # org B document -> org A chunk (incoming for org A)
    report_a = await repo.check_graph_consistency(ORG_A)
    assert report_a.cross_organization_edges == 1


def test_scoped_queries_bind_the_organization_on_every_match() -> None:
    queries = [
        repo.duplicate_key_cypher(label, key, scoped=True) for label, key in NODE_KEYS.items()
    ]
    queries += list(repo.orphan_cyphers(scoped=True).values())
    for cypher in queries:
        assert "{organization_id: $organization_id}" in cypher.split("\n", 1)[0]
    assert "$organization_id" in repo.cross_organization_cypher(scoped=True)
    assert "$organization_id" not in repo.cross_organization_cypher(scoped=False)
    for cypher in [
        repo.duplicate_key_cypher(label, key, scoped=False) for label, key in NODE_KEYS.items()
    ]:
        # Unscoped duplicates still group by organization: the key is (organization, id).
        assert "n.organization_id AS org" in cypher


# ---------------------------------------------------------------------------
# Script
# ---------------------------------------------------------------------------


@pytest.fixture
def no_connect(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def _init() -> None:
        calls.append("init")

    async def _close() -> None:
        calls.append("close")

    monkeypatch.setattr(script, "init_neo4j", _init)
    monkeypatch.setattr(script, "close_neo4j", _close)
    return calls


async def test_script_consistent_exit_zero(
    seeded: _SeededGraph, no_connect: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert await script.run() == script.EXIT_CONSISTENT
    assert no_connect == ["init", "close"]
    assert json.loads(capsys.readouterr().out)["consistent"] is True


async def test_script_inconsistent_exit_one(
    seeded: _SeededGraph, no_connect: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    _broken_org_a(seeded)
    assert await script.run(UUID(ORG_A)) == script.EXIT_INCONSISTENT
    out = json.loads(capsys.readouterr().out)
    assert out["organization_id"] == ORG_A and out["duplicate_keys"]["Document"] == 1


async def test_script_not_checked_exit_two(
    seeded: _SeededGraph, no_connect: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    seeded.fail = True
    assert await script.run() == script.EXIT_NOT_CHECKED
    assert json.loads(capsys.readouterr().out)["checked"] is False


async def test_script_skips_when_graph_disabled(
    monkeypatch: pytest.MonkeyPatch, no_connect: list[str]
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    assert await script.run() == script.EXIT_CONSISTENT
    assert no_connect == []


def test_script_main_parses_organization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    async def _run(organization_id: Any = None) -> int:
        seen.append(organization_id)
        return 0

    monkeypatch.setattr(script, "run", _run)
    assert script.main(["--organization-id", ORG_A]) == 0
    assert script.main([]) == 0
    assert [str(v) if v else v for v in seen] == [ORG_A, None]
    with pytest.raises(SystemExit):
        script.parse_args(["--organization-id", "not-a-uuid"])


# ---------------------------------------------------------------------------
# GET /admin/graph/health?include_consistency=true
# ---------------------------------------------------------------------------


def _principal(role: str = "owner", organization_id: str | None = ORG_A) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id="user-1", organization_id=organization_id, roles=[role], auth_provider="app"
    )


def _get(
    monkeypatch: pytest.MonkeyPatch,
    principal: AuthenticatedPrincipal,
    *,
    query: str = "",
    healthy: bool = True,
) -> Any:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "neo4j_uri", "bolt://localhost:7687")
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", MagicMock())
    monkeypatch.setattr(
        "app.interfaces.http.graph_health.check_neo4j_health", AsyncMock(return_value=healthy)
    )
    app.dependency_overrides[get_current_principal] = lambda: principal
    try:
        return TestClient(app).get(f"/api/v1/admin/graph/health{query}")
    finally:
        app.dependency_overrides.pop(get_current_principal, None)


def _patch_check(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []

    async def _check(organization_id: Any = None) -> GraphConsistencyReport:
        calls.append(organization_id)
        return GraphConsistencyReport(
            organization_id=str(organization_id),
            checked=True,
            duplicate_keys={"Document": 2},
        )

    monkeypatch.setattr("app.interfaces.http.graph_health.check_graph_consistency", _check)
    return calls


def test_health_runs_consistency_for_the_callers_organization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch_check(monkeypatch)
    response = _get(monkeypatch, _principal(), query="?include_consistency=true")
    assert response.status_code == 200
    body = response.json()
    assert calls == [ORG_A]
    assert body["consistency"]["organization_id"] == ORG_A
    assert body["consistency"]["duplicate_keys"] == {"Document": 2}
    assert body["consistency"]["consistent"] is False


def test_health_without_flag_does_not_run_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_check(monkeypatch)
    response = _get(monkeypatch, _principal())
    assert response.status_code == 200
    assert response.json()["consistency"] is None
    assert calls == []


def test_health_unhealthy_graph_skips_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_check(monkeypatch)
    response = _get(monkeypatch, _principal(), query="?include_consistency=true", healthy=False)
    assert response.json()["consistency"] is None
    assert calls == []


@pytest.mark.isolation
def test_health_never_checks_every_organization(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_check(monkeypatch)
    response = _get(
        monkeypatch, _principal(organization_id=None), query="?include_consistency=true"
    )
    assert response.status_code == 200
    assert response.json()["consistency"] == {
        "organization_id": None,
        "checked": False,
        "duplicate_keys": {},
        "orphans": {},
        "cross_organization_edges": 0,
        "detail": "organization_required",
        "consistent": False,
    }
    assert calls == []


def test_health_consistency_forbidden_for_members(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_check(monkeypatch)
    response = _get(monkeypatch, _principal(role="member"), query="?include_consistency=true")
    assert response.status_code == 403
    assert calls == []


def test_health_rejects_an_invalid_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _patch_check(monkeypatch)
    response = _get(monkeypatch, _principal(), query="?include_consistency=maybe")
    assert response.status_code == 422
    assert calls == []
