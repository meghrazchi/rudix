# ruff: noqa: I001
"""Document relation API (R14-08): related documents, neighbourhood graph and path.

Neo4j is ``QueryFakeGraph`` (evaluates the generated Cypher's predicates), Postgres is the
test database. Covers grouping, evidence, pagination, validation, authorization (graph
permission and per-document policy), cross-organization isolation, stale graph data and
safe errors.
"""

from tests.cov_http3_support import seed_org, seed_user

from uuid import uuid4

import pytest
from graph_relation_query_fakes import QueryFakeGraph
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import app.clients.neo4j_client as neo4j_module
from app.core.config import settings
from app.models.authorization import ResourceAccessDeny
from app.models.document import Document
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]


@pytest.fixture
def graph(monkeypatch: pytest.MonkeyPatch) -> QueryFakeGraph:
    fake = QueryFakeGraph()
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    # These tests cover the reads from Neo4j; test_stored_relations_* cover PostgreSQL.
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    monkeypatch.setattr(settings, "neo4j_database", "neo4j")
    monkeypatch.setattr(settings, "graph_relation_cache_ttl_seconds", 0)
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", fake)
    return fake


async def _doc(
    session: AsyncSession, org: Organization, user: User, name: str, status: str = "indexed"
) -> Document:
    document = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename=name,
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"uploads/{uuid4()}.pdf",
        status=status,
    )
    session.add(document)
    await session.commit()
    return document


class World:
    def __init__(self) -> None:
        self.org: Organization
        self.admin: User
        self.admin_headers: dict[str, str]
        self.docs: dict[str, Document] = {}

    def id(self, name: str) -> str:
        return str(self.docs[name].id)


async def _world(session: AsyncSession, *names: str) -> World:
    world = World()
    world.org = await seed_org(session)
    world.admin, world.admin_headers = await seed_user(session, world.org, OrganizationRole.admin)
    for name in names:
        world.docs[name] = await _doc(session, world.org, world.admin, f"{name}.pdf")
    return world


def _link(graph: QueryFakeGraph, world: World, rel: str, a: str, b: str, **kw: object) -> None:
    graph.add_relation(rel, str(world.org.id), world.id(a), world.id(b), **kw)  # type: ignore[arg-type]


def _url(world: World, name: str, suffix: str = "") -> str:
    return f"/api/v1/documents/{world.id(name)}/relations{suffix}"


async def test_related_groups_by_type_with_reason_and_evidence(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "c", "d")
    _link(graph, w, "SUPERSEDES", "a", "b", confidence=1.0)
    _link(
        graph,
        w,
        "REFERENCES",
        "c",
        "a",
        confidence=0.9,
        anchor="x" * 500,
        match="exact_title",
        page_number=4,
        reviewed=True,
    )
    _link(
        graph,
        w,
        "SHARES_ENTITY",
        "a",
        "d",
        confidence=0.8,
        entity_count=12,
        top_entity_ids=[f"e{i}" for i in range(15)],
    )
    resp = await cov_client.get(_url(w, "a"), headers=w.admin_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert [g["relation_type"] for g in body["groups"]] == [
        "SUPERSEDES",
        "REFERENCES",
        "SHARES_ENTITY",
    ]
    assert (body["count"], body["limit"], body["offset"], body["has_more"]) == (3, 20, 0, False)
    sup, ref, shared = (g["items"][0] for g in body["groups"])
    assert sup["document"]["filename"] == "b.pdf" and sup["reason"] == "supersedes"
    assert sup["direction"] == "out"
    assert ref["document"]["filename"] == "c.pdf" and ref["reason"] == "referenced_by"
    assert ref["direction"] == "in"
    assert len(ref["evidence"]["anchor"]) == 200
    assert (ref["evidence"]["match"], ref["evidence"]["page_number"]) == ("exact_title", 4)
    assert ref["evidence"]["reviewed"] is True
    assert shared["evidence"]["entity_count"] == 12
    assert len(shared["evidence"]["shared_entity_ids"]) == 10
    assert "text" not in str(body).lower().replace("context", "")


async def test_related_paginates_and_filters_types(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "c", "d")
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9, score=0.91)
    _link(graph, w, "SIMILAR_TO", "a", "c", confidence=0.8, score=0.85)
    _link(graph, w, "REFERENCES", "a", "d", confidence=0.7)
    first = (
        await cov_client.get(_url(w, "a"), headers=w.admin_headers, params={"limit": 2})
    ).json()
    assert (first["count"], first["has_more"]) == (2, True)
    second = (
        await cov_client.get(
            _url(w, "a"), headers=w.admin_headers, params={"limit": 2, "offset": 2}
        )
    ).json()
    assert (second["count"], second["has_more"]) == (1, False)
    only = (
        await cov_client.get(_url(w, "a"), headers=w.admin_headers, params={"types": "SIMILAR_TO"})
    ).json()
    assert [g["relation_type"] for g in only["groups"]] == ["SIMILAR_TO"]
    assert only["count"] == 2


async def test_related_has_more_only_when_a_next_page_can_be_fetched(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    graph: QueryFakeGraph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "graph_relation_query_max_limit", 3)
    w = await _world(db_session, "a", "b", "c", "d", "e", "f")
    for name in ("b", "c", "d", "e", "f"):
        _link(graph, w, "SIMILAR_TO", "a", name, confidence=0.9)
    page = (
        await cov_client.get(
            _url(w, "a"), headers=w.admin_headers, params={"limit": 2, "offset": 1}
        )
    ).json()
    assert (page["count"], page["has_more"]) == (2, False)
    first = (
        await cov_client.get(_url(w, "a"), headers=w.admin_headers, params={"limit": 2})
    ).json()
    assert (first["count"], first["has_more"]) == (2, True)
    past = (
        await cov_client.get(_url(w, "a"), headers=w.admin_headers, params={"offset": 10})
    ).json()
    assert (past["count"], past["has_more"]) == (0, False)


async def test_inactive_documents_are_dropped_for_admins_too(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b")
    w.docs["dying"] = await _doc(db_session, w.org, w.admin, "dying.pdf", status="deleting")
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    _link(graph, w, "SIMILAR_TO", "a", "dying", confidence=0.9)
    body = (await cov_client.get(_url(w, "a"), headers=w.admin_headers)).json()
    assert [i["document"]["filename"] for g in body["groups"] for i in g["items"]] == ["b.pdf"]


async def test_related_validates_query(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a")
    for params in ({"limit": 0}, {"limit": 51}, {"offset": -1}, {"offset": 201}):
        resp = await cov_client.get(_url(w, "a"), headers=w.admin_headers, params=params)
        assert resp.status_code == 422
    bad = await cov_client.get(
        _url(w, "a"), headers=w.admin_headers, params={"types": "IN_COLLECTION"}
    )
    assert (bad.status_code, bad.json()["detail"]) == (422, "invalid_relation_request")
    assert "IN_COLLECTION" not in bad.text


async def test_authentication_permission_and_missing_document(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a")
    assert (await cov_client.get(_url(w, "a"))).status_code in {401, 403}
    _, billing = await seed_user(db_session, w.org, OrganizationRole.billing_admin)
    assert (await cov_client.get(_url(w, "a"), headers=billing)).status_code == 403
    assert (await cov_client.get(_url(w, "a", "/graph"), headers=billing)).status_code == 403
    missing = await cov_client.get(
        f"/api/v1/documents/{uuid4()}/relations", headers=w.admin_headers
    )
    assert missing.status_code == 404
    junk = await cov_client.get("/api/v1/documents/not-a-uuid/relations", headers=w.admin_headers)
    assert junk.status_code in {404, 422}


@pytest.mark.isolation
async def test_other_organization_is_invisible(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b")
    other = await seed_org(db_session, "Other")
    other_admin, other_headers = await seed_user(db_session, other, OrganizationRole.admin)
    foreign = await _doc(db_session, other, other_admin, "foreign.pdf")
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    # a relation in the caller's graph whose far end is a document of another organization
    graph.add_relation(
        "SIMILAR_TO",
        str(w.org.id),
        w.id("a"),
        str(foreign.id),
        confidence=0.9,
        b_org=str(other.id),
    )
    body = (await cov_client.get(_url(w, "a"), headers=w.admin_headers)).json()
    assert [i["document"]["document_id"] for g in body["groups"] for i in g["items"]] == [w.id("b")]
    # the other organization cannot read the first organization's document, nor see its graph
    assert (await cov_client.get(_url(w, "a"), headers=other_headers)).status_code == 404
    assert (await cov_client.get(_url(w, "a", "/graph"), headers=other_headers)).status_code == 404
    path = await cov_client.get(
        "/api/v1/documents/relations/path",
        headers=other_headers,
        params={"from_document_id": w.id("a"), "to_document_id": str(foreign.id)},
    )
    assert path.status_code == 404


@pytest.mark.isolation
async def test_unreadable_documents_never_appear(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "secret", "c")
    viewer, viewer_headers = await seed_user(db_session, w.org, OrganizationRole.viewer)
    db_session.add(
        ResourceAccessDeny(
            organization_id=w.org.id,
            user_id=viewer.id,
            principal_type="user",
            principal_value=str(viewer.id),
            resource_type="document",
            resource_id=w.id("secret"),
            action="read_only",
            status="active",
        )
    )
    await db_session.commit()
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    _link(graph, w, "SIMILAR_TO", "a", "secret", confidence=0.95)
    _link(graph, w, "REFERENCES", "secret", "c", confidence=0.9)  # c only via secret
    _link(graph, w, "SIMILAR_TO", "a", "c", confidence=0.8)
    related = (await cov_client.get(_url(w, "a"), headers=viewer_headers)).json()
    ids = [i["document"]["document_id"] for g in related["groups"] for i in g["items"]]
    assert sorted(ids) == sorted([w.id("b"), w.id("c")])
    assert w.id("secret") not in str(
        (
            await cov_client.get(
                _url(w, "a", "/graph"), headers=viewer_headers, params={"depth": 2}
            )
        ).text
    )
    # the denied document itself is a 404, and it is not a path end or a path stop
    assert (await cov_client.get(_url(w, "secret"), headers=viewer_headers)).status_code == 404
    path = await cov_client.get(
        "/api/v1/documents/relations/path",
        headers=viewer_headers,
        params={"from_document_id": w.id("a"), "to_document_id": w.id("secret")},
    )
    assert path.status_code == 404
    through = await cov_client.get(
        "/api/v1/documents/relations/path",
        headers=viewer_headers,
        params={"from_document_id": w.id("b"), "to_document_id": w.id("c")},
    )
    assert through.status_code == 200
    assert w.id("secret") not in through.text
    # an administrator sees everything
    admin_ids = [
        i["document"]["document_id"]
        for g in (await cov_client.get(_url(w, "a"), headers=w.admin_headers)).json()["groups"]
        for i in g["items"]
    ]
    assert w.id("secret") in admin_ids


async def test_readable_set_cap_leaves_documents_out_but_keeps_the_anchor(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    graph: QueryFakeGraph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "graph_relation_readable_max_documents", 1)
    w = await _world(db_session, "a", "b", "c")
    _, headers = await seed_user(db_session, w.org, OrganizationRole.viewer)
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    _link(graph, w, "SIMILAR_TO", "a", "c", confidence=0.9)
    body = (await cov_client.get(_url(w, "a"), headers=headers)).json()
    lowest = min(w.id("a"), w.id("b"), w.id("c"))
    returned = {i["document"]["document_id"] for g in body["groups"] for i in g["items"]}
    # the cap keeps only the lowest readable id; the anchor is always included
    assert returned == {lowest} - {w.id("a")}


async def test_path_ends_past_the_readable_cap_are_still_readable(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    graph: QueryFakeGraph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "graph_relation_readable_max_documents", 1)
    w = await _world(db_session, "a", "b")
    _, headers = await seed_user(db_session, w.org, OrganizationRole.viewer)
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    resp = await cov_client.get(
        "/api/v1/documents/relations/path",
        headers=headers,
        params={"from_document_id": w.id("a"), "to_document_id": w.id("b")},
    )
    assert resp.status_code == 200
    assert resp.json()["found"] is True


async def test_graph_drops_nodes_left_without_an_edge(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "c")
    ghost = str(uuid4())
    graph.add_relation("SIMILAR_TO", str(w.org.id), w.id("a"), ghost, confidence=0.9)
    graph.add_relation("SIMILAR_TO", str(w.org.id), ghost, w.id("c"), confidence=0.9)
    body = (
        await cov_client.get(
            f"/api/v1/documents/{w.id('a')}/relations/graph",
            headers=w.admin_headers,
            params={"depth": 2},
        )
    ).json()
    assert [n["document"]["document_id"] for n in body["nodes"]] == [w.id("a")]
    assert body["edges"] == []


async def test_stale_and_deleted_documents_are_dropped(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b")
    w.docs["gone"] = await _doc(db_session, w.org, w.admin, "gone.pdf", status="deleted")
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    _link(graph, w, "SIMILAR_TO", "a", "gone", confidence=0.9)
    graph.add_relation("SIMILAR_TO", str(w.org.id), w.id("a"), str(uuid4()), confidence=0.9)
    body = (await cov_client.get(_url(w, "a"), headers=w.admin_headers)).json()
    assert [i["document"]["filename"] for g in body["groups"] for i in g["items"]] == ["b.pdf"]


async def test_graph_off_unavailable_and_failed_reads_are_safe_503(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    graph: QueryFakeGraph,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = await _world(db_session, "a", "b")
    path_params = {"from_document_id": w.id("a"), "to_document_id": w.id("b")}
    path_url = "/api/v1/documents/relations/path"
    graph.fail_reads = True
    for url, params in (
        (_url(w, "a"), None),
        (_url(w, "a", "/graph"), None),
        (path_url, path_params),
    ):
        resp = await cov_client.get(url, headers=w.admin_headers, params=params)
        assert (resp.status_code, resp.json()["detail"]) == (503, "enterprise_graph_unavailable")
        assert "Cypher" not in resp.text and "neo4j" not in resp.text.lower()
    graph.fail_reads = False
    monkeypatch.setattr(neo4j_module, "_neo4j_driver", None)
    monkeypatch.setattr(settings, "neo4j_uri", "")
    for url, params in (
        (_url(w, "a"), None),
        (_url(w, "a", "/graph"), None),
        (path_url, path_params),
    ):
        resp = await cov_client.get(url, headers=w.admin_headers, params=params)
        assert resp.status_code == 503
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    off = await cov_client.get(_url(w, "a"), headers=w.admin_headers)
    assert (off.status_code, off.json()["detail"]) == (503, "enterprise_graph_disabled")


async def test_graph_endpoint_nodes_edges_and_caps(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "c", "d")
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    _link(graph, w, "REFERENCES", "b", "c", confidence=0.9)
    _link(graph, w, "SIMILAR_TO", "c", "d", confidence=0.9)
    one = (await cov_client.get(_url(w, "a", "/graph"), headers=w.admin_headers)).json()
    assert one["depth"] == 1
    assert {n["document"]["filename"] for n in one["nodes"]} == {"a.pdf", "b.pdf"}
    seed = next(n for n in one["nodes"] if n["is_seed"])
    assert (seed["document"]["filename"], seed["hops"]) == ("a.pdf", 0)
    assert [e["reason"] for e in one["edges"]] == ["similar_content"]
    two = (
        await cov_client.get(_url(w, "a", "/graph"), headers=w.admin_headers, params={"depth": 2})
    ).json()
    assert {n["document"]["filename"] for n in two["nodes"]} == {"a.pdf", "b.pdf", "c.pdf"}
    assert len(two["edges"]) == 2
    for params in ({"depth": 3}, {"depth": 0}, {"limit": 51}, {"limit": 0}):
        resp = await cov_client.get(_url(w, "a", "/graph"), headers=w.admin_headers, params=params)
        assert resp.status_code == 422
    bad = await cov_client.get(
        _url(w, "a", "/graph"), headers=w.admin_headers, params={"types": "HAS_CHUNK"}
    )
    assert bad.status_code == 422


async def test_path_found_missing_and_validation(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "c", "d")
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    _link(graph, w, "REFERENCES", "b", "c", confidence=0.9)
    url = "/api/v1/documents/relations/path"

    def params(a: str, b: str, **extra: object) -> dict[str, object]:
        return {"from_document_id": w.id(a), "to_document_id": w.id(b), **extra}

    found = (await cov_client.get(url, headers=w.admin_headers, params=params("a", "c"))).json()
    assert (found["found"], found["hops"]) == (True, 2)
    assert [d["filename"] for d in found["documents"]] == ["a.pdf", "b.pdf", "c.pdf"]
    assert len(found["edges"]) == 2
    none = (await cov_client.get(url, headers=w.admin_headers, params=params("a", "d"))).json()
    assert (none["found"], none["hops"], none["documents"], none["edges"]) == (False, 0, [], [])
    short = (
        await cov_client.get(url, headers=w.admin_headers, params=params("a", "c", max_hops=1))
    ).json()
    assert short["found"] is False
    same = await cov_client.get(url, headers=w.admin_headers, params=params("a", "a"))
    assert (same.status_code, same.json()["detail"]) == (422, "invalid_relation_request")
    for extra in ({"max_hops": 0}, {"max_hops": 4}):
        resp = await cov_client.get(url, headers=w.admin_headers, params=params("a", "c", **extra))
        assert resp.status_code == 422
    missing = await cov_client.get(
        url,
        headers=w.admin_headers,
        params={"from_document_id": w.id("a"), "to_document_id": str(uuid4())},
    )
    assert missing.status_code == 404
    badtype = await cov_client.get(
        url, headers=w.admin_headers, params=params("a", "c", types="HAS_TOPIC")
    )
    assert badtype.status_code == 422


async def test_path_hides_a_path_through_a_document_unknown_to_postgres(
    cov_client: AsyncClient, db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "c")
    ghost = str(uuid4())
    graph.add_relation("SIMILAR_TO", str(w.org.id), w.id("a"), ghost, confidence=0.9)
    graph.add_relation("SIMILAR_TO", str(w.org.id), ghost, w.id("c"), confidence=0.9)
    resp = await cov_client.get(
        "/api/v1/documents/relations/path",
        headers=w.admin_headers,
        params={"from_document_id": w.id("a"), "to_document_id": w.id("c")},
    )
    assert resp.json()["found"] is False


async def test_ref_lookup_ignores_values_that_are_not_ids(db_session: AsyncSession) -> None:
    from app.application.graph.document_relation_api import _refs

    org = await seed_org(db_session)
    assert await _refs(db_session, org.id, ["not-a-uuid"], for_ai=False) == {}
    assert await _refs(db_session, org.id, [], for_ai=False) == {}
