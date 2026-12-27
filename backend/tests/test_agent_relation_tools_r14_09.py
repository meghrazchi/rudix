"""Document relation agent and MCP tools (R14-09): ``get_related_documents`` and
``explain_relation`` through the executor, with validation, authorization (graph permission
and per-document policy), cross-organization isolation, selection rules and safe errors.

Neo4j is ``QueryFakeGraph`` (evaluates the generated Cypher's predicates), Postgres is the
test database.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any
from uuid import uuid4

import pytest
from graph_relation_query_fakes import QueryFakeGraph
from sqlalchemy.ext.asyncio import AsyncSession

import app.clients.neo4j_client as neo4j_module
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.schemas import (
    AgentRuntimeMode,
    ToolCall,
    ToolErrorCode,
    ToolResult,
    ToolSurface,
)
from app.domains.agents.services import AgentToolExecutor, ToolRegistry, build_default_tool_specs
from app.domains.agents.services.document_relation_tools import (
    DocumentRelationToolService,
    register_document_relation_handlers,
)
from app.domains.agents.services.tool_input_schemas import input_schema_for, validate_value
from app.domains.agents.services.tool_model_texts import RESULT_SUMMARY_SCHEMAS
from app.domains.agents.services.tool_selector import (
    ToolSelectionInput,
    flags_to_resolve,
    select_tools,
)
from app.mcp.tool_catalog import build_mcp_tool_bindings
from app.models.authorization import ResourceAccessDeny
from app.models.document import Document
from app.models.enums import AgentRunStatus
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]


class _SessionScope(AbstractAsyncContextManager[AsyncSession]):
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(self, *exc: object) -> bool:
        return False


def _factory(session: AsyncSession) -> Callable[[], _SessionScope]:
    return lambda: _SessionScope(session)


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


class World:
    def __init__(self, org: Organization, user: User) -> None:
        self.org = org
        self.user = user
        self.docs: dict[str, Document] = {}

    def id(self, name: str) -> str:
        return str(self.docs[name].id)

    def principal(self, role: str = "member", **kw: Any) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(
            user_id=str(self.user.id),
            organization_id=str(self.org.id),
            roles=[role],
            auth_provider="app",
            **kw,
        )


async def _world(session: AsyncSession, *names: str, role: str = "member") -> World:
    suffix = uuid4().hex[:8]
    org = Organization(name=f"Rel {suffix}", slug=f"rel-{suffix}")
    session.add(org)
    await session.flush()
    user = User(organization_id=org.id, external_auth_id=f"rel-{suffix}", email=f"{suffix}@x.io")
    session.add(user)
    await session.flush()
    session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
    world = World(org, user)
    for name in names:
        document = Document(
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename=f"{name}.pdf",
            file_type="pdf",
            storage_bucket="documents",
            storage_object_key=f"uploads/{uuid4()}.pdf",
            status="deleted" if name.startswith("gone") else "indexed",
        )
        session.add(document)
        world.docs[name] = document
    await session.commit()
    return world


def _link(graph: QueryFakeGraph, w: World, rel: str, a: str, b: str, **kw: Any) -> None:
    graph.add_relation(rel, str(w.org.id), w.id(a), w.id(b), **kw)


async def _execute(
    session: AsyncSession,
    w: World,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    principal: AuthenticatedPrincipal | None = None,
    surface: ToolSurface = ToolSurface.api,
) -> ToolResult:
    registry = ToolRegistry(specs=build_default_tool_specs())
    register_document_relation_handlers(
        registry=registry,
        service=DocumentRelationToolService(session_factory=_factory(session)),
    )
    executor = AgentToolExecutor(registry=registry, repository=AgentRunRepository())
    run = await AgentRunRepository().create_agent_run(
        session,
        organization_id=w.org.id,
        user_id=w.user.id,
        status=AgentRunStatus.running.value,
    )
    return await executor.execute(
        session=session,
        call=ToolCall(
            run_id=str(run.id),
            tool_name=tool_name,
            organization_id=str(w.org.id),
            user_id=str(w.user.id),
            surface=surface,
            arguments=arguments,
        ),
        principal=principal or w.principal(),
    )


def _shape(tool_name: str, output: dict[str, Any]) -> None:
    assert validate_value(output, RESULT_SUMMARY_SCHEMAS[tool_name]) is None


# --- get_related_documents ---------------------------------------------------------------


async def test_related_documents_pages_compact_rows(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "c", "d")
    _link(graph, w, "SUPERSEDES", "b", "a")
    _link(graph, w, "REFERENCES", "a", "c", confidence=0.9, anchor="see " + "x" * 300)
    _link(graph, w, "SIMILAR_TO", "a", "d", confidence=0.8, score=0.91)

    first = await _execute(
        db_session, w, "get_related_documents", {"document_id": w.id("a"), "limit": 2}
    )

    assert first.success and first.output is not None
    _shape("get_related_documents", first.output)
    out = first.output
    assert (out["limit"], out["offset"], out["has_more"], out["next_offset"]) == (2, 0, True, 2)
    rows = out["items"]
    assert [(r["filename"], r["reason"]) for r in rows] == [
        ("b.pdf", "superseded_by"),
        ("c.pdf", "references"),
    ]
    assert set(rows[0]) == {
        "document_id",
        "filename",
        "file_type",
        "relation_type",
        "reason",
        "direction",
        "confidence",
        "score",
    }
    assert len(rows[1]["anchor"]) == 120 and "anchor" not in rows[0]
    second = await _execute(
        db_session,
        w,
        "get_related_documents",
        {"document_id": w.id("a"), "limit": 2, "offset": 2, "types": ["SIMILAR_TO", "SIMILAR_TO"]},
    )
    assert second.output is not None
    assert second.output["items"] == [] and second.output["next_offset"] is None
    only_similar = await _execute(
        db_session, w, "get_related_documents", {"document_id": w.id("a"), "types": ["SIMILAR_TO"]}
    )
    assert only_similar.output is not None
    assert [r["filename"] for r in only_similar.output["items"]] == ["d.pdf"]


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"document_id": "not-a-uuid"},
        {"document_id": "DOC", "limit": 0},
        {"document_id": "DOC", "limit": 21},
        {"document_id": "DOC", "offset": 201},
        {"document_id": "DOC", "types": []},
        {"document_id": "DOC", "types": "SIMILAR_TO"},
        {"document_id": "DOC", "types": ["IN_COLLECTION"]},
        {"document_id": "DOC", "types": [1]},
    ],
)
async def test_related_documents_rejects_invalid_arguments(
    db_session: AsyncSession, graph: QueryFakeGraph, arguments: dict[str, Any]
) -> None:
    w = await _world(db_session, "a")
    if arguments.get("document_id") == "DOC":
        arguments = {**arguments, "document_id": w.id("a")}
    result = await _execute(db_session, w, "get_related_documents", arguments)
    assert not result.success and result.error is not None
    assert result.error.code is ToolErrorCode.validation_failed


async def test_related_documents_hides_unreadable_documents(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "secret", "gone")
    db_session.add(
        ResourceAccessDeny(
            organization_id=w.org.id,
            user_id=w.user.id,
            principal_type="user",
            principal_value=str(w.user.id),
            resource_type="document",
            resource_id=w.id("secret"),
            action="read_only",
            status="active",
        )
    )
    await db_session.commit()
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    _link(graph, w, "SIMILAR_TO", "a", "secret", confidence=0.95)
    _link(graph, w, "REFERENCES", "a", "gone", confidence=0.95)

    result = await _execute(db_session, w, "get_related_documents", {"document_id": w.id("a")})
    assert result.output is not None
    assert [r["filename"] for r in result.output["items"]] == ["b.pdf"]
    assert w.id("secret") not in str(result.output)

    for name in ("secret", "gone"):
        denied = await _execute(db_session, w, "get_related_documents", {"document_id": w.id(name)})
        assert not denied.success and denied.error is not None
        assert denied.error.code is ToolErrorCode.authorization_failed


async def test_related_documents_never_crosses_organizations(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b")
    other = await _world(db_session, "x")
    _link(graph, w, "SIMILAR_TO", "a", "b")
    # A relation stored under the first organization that points at another organization's
    # document (a corrupted edge) is not followed.
    graph.add_relation(
        "REFERENCES", str(w.org.id), w.id("a"), other.id("x"), b_org=str(other.org.id)
    )

    own = await _execute(db_session, w, "get_related_documents", {"document_id": w.id("a")})
    assert own.output is not None
    assert [r["filename"] for r in own.output["items"]] == ["b.pdf"]
    # The other organization's principal cannot read the first organization's document.
    foreign = await _execute(
        db_session,
        w,
        "get_related_documents",
        {"document_id": w.id("a")},
        principal=other.principal(),
    )
    assert not foreign.success and foreign.error is not None
    assert foreign.error.code is ToolErrorCode.authorization_failed


async def test_related_documents_requires_graph_view(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a")
    no_graph = w.principal(api_key_permissions=frozenset({"documents:view"}))
    result = await _execute(
        db_session, w, "get_related_documents", {"document_id": w.id("a")}, principal=no_graph
    )
    assert not result.success and result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed
    with_graph = w.principal(api_key_permissions=frozenset({"graph:view", "documents:view"}))
    allowed = await _execute(
        db_session, w, "get_related_documents", {"document_id": w.id("a")}, principal=with_graph
    )
    assert allowed.success


async def test_relation_tools_are_unavailable_without_the_graph(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = await _world(db_session, "a", "b")
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    for tool, arguments in (
        ("get_related_documents", {"document_id": w.id("a")}),
        ("explain_relation", {"from_document_id": w.id("a"), "to_document_id": w.id("b")}),
    ):
        result = await _execute(db_session, w, tool, arguments)
        assert not result.success and result.error is not None
        assert result.error.code is ToolErrorCode.tool_unavailable
        assert result.error.safe_message == "Tool is unavailable."
        assert "graph" not in str(result.error.details).lower() or result.error.details == {
            "tool_name": tool
        }


async def test_graph_failures_are_safe(
    db_session: AsyncSession, graph: QueryFakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    w = await _world(db_session, "a", "b")

    class _Broken:
        def session(self, **_: Any) -> Any:
            raise RuntimeError("bolt://neo4j:secret@db refused")

    monkeypatch.setattr(neo4j_module, "_neo4j_driver", _Broken())
    for tool, arguments in (
        ("get_related_documents", {"document_id": w.id("a")}),
        ("explain_relation", {"from_document_id": w.id("a"), "to_document_id": w.id("b")}),
    ):
        result = await _execute(db_session, w, tool, arguments)
        assert not result.success and result.error is not None
        assert result.error.code is ToolErrorCode.tool_unavailable
        assert "secret" not in result.model_dump_json()


async def test_related_documents_invalid_request_from_the_api_is_validation(
    db_session: AsyncSession, graph: QueryFakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.application.graph import document_relation_api as api_module

    w = await _world(db_session, "a")

    async def _invalid(*_: Any, **__: Any) -> Any:
        raise api_module.InvalidRelationRequestError("bad")

    monkeypatch.setattr(api_module.DocumentRelationApiService, "related", _invalid)
    result = await _execute(db_session, w, "get_related_documents", {"document_id": w.id("a")})
    assert result.error is not None and result.error.code is ToolErrorCode.validation_failed


# --- explain_relation --------------------------------------------------------------------


async def test_explain_relation_returns_the_path_with_reasons(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b", "c", "far")
    _link(graph, w, "REFERENCES", "a", "b", confidence=0.9)
    _link(graph, w, "VERSION_OF", "c", "b", confidence=0.7)

    result = await _execute(
        db_session,
        w,
        "explain_relation",
        {"from_document_id": w.id("a"), "to_document_id": w.id("c")},
    )
    assert result.success and result.output is not None
    _shape("explain_relation", result.output)
    out = result.output
    assert out["found"] is True and out["hops"] == 2
    assert [d["filename"] for d in out["documents"]] == ["a.pdf", "b.pdf", "c.pdf"]
    assert [(s["relation_type"], s["reason"]) for s in out["steps"]] == [
        ("REFERENCES", "references"),
        ("VERSION_OF", "version_of"),
    ]
    one_hop = await _execute(
        db_session,
        w,
        "explain_relation",
        {"from_document_id": w.id("a"), "to_document_id": w.id("c"), "max_hops": 1},
    )
    assert one_hop.output is not None and one_hop.output["found"] is False
    none = await _execute(
        db_session,
        w,
        "explain_relation",
        {"from_document_id": w.id("a"), "to_document_id": w.id("far")},
    )
    assert none.output is not None
    assert (none.output["found"], none.output["steps"], none.output["documents"]) == (
        False,
        [],
        [],
    )


@pytest.mark.parametrize(
    "arguments",
    [
        {"from_document_id": "A"},
        {"from_document_id": "A", "to_document_id": "A"},
        {"from_document_id": "A", "to_document_id": "B", "max_hops": 4},
        {"from_document_id": "A", "to_document_id": "B", "max_hops": 0},
        {"from_document_id": "x", "to_document_id": "B"},
    ],
)
async def test_explain_relation_rejects_invalid_arguments(
    db_session: AsyncSession, graph: QueryFakeGraph, arguments: dict[str, Any]
) -> None:
    w = await _world(db_session, "a", "b")
    mapping = {"A": w.id("a"), "B": w.id("b")}
    resolved = {k: mapping.get(v, v) if isinstance(v, str) else v for k, v in arguments.items()}
    result = await _execute(db_session, w, "explain_relation", resolved)
    assert result.error is not None and result.error.code is ToolErrorCode.validation_failed


async def test_explain_relation_hides_unreadable_and_foreign_documents(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "secret", "gone")
    other = await _world(db_session, "x")
    db_session.add(
        ResourceAccessDeny(
            organization_id=w.org.id,
            user_id=w.user.id,
            principal_type="user",
            principal_value=str(w.user.id),
            resource_type="document",
            resource_id=w.id("secret"),
            action="read_only",
            status="active",
        )
    )
    await db_session.commit()
    _link(graph, w, "REFERENCES", "a", "secret")
    _link(graph, w, "REFERENCES", "a", "gone")
    pairs = [(w.id("a"), target) for target in (w.id("secret"), w.id("gone"), other.id("x"))]
    pairs += [(w.id("secret"), w.id("a")), (w.id("gone"), w.id("a"))]
    for from_id, to_id in pairs:
        result = await _execute(
            db_session,
            w,
            "explain_relation",
            {"from_document_id": from_id, "to_document_id": to_id},
        )
        assert not result.success and result.error is not None
        assert result.error.code is ToolErrorCode.authorization_failed
        assert "secret.pdf" not in result.model_dump_json()
        assert "gone.pdf" not in result.model_dump_json()


async def test_explain_relation_maps_an_unreadable_end_from_the_api_to_authorization(
    db_session: AsyncSession, graph: QueryFakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A document that turns unreadable between the check and the path read stays hidden."""
    from app.application.graph import document_relation_api as api_module

    w = await _world(db_session, "a", "b")

    async def _unreadable(*_: Any, **__: Any) -> Any:
        raise api_module.DocumentNotReadableError

    monkeypatch.setattr(api_module.DocumentRelationApiService, "path", _unreadable)
    result = await _execute(
        db_session,
        w,
        "explain_relation",
        {"from_document_id": w.id("a"), "to_document_id": w.id("b")},
    )
    assert result.error is not None and result.error.code is ToolErrorCode.authorization_failed


async def test_explain_relation_requires_graph_view(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b")
    result = await _execute(
        db_session,
        w,
        "explain_relation",
        {"from_document_id": w.id("a"), "to_document_id": w.id("b")},
        principal=w.principal(api_key_permissions=frozenset()),
    )
    assert result.error is not None and result.error.code is ToolErrorCode.authorization_failed


async def test_tools_reject_principals_without_a_valid_user(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a")
    broken = AuthenticatedPrincipal(
        user_id="not-a-uuid", organization_id=str(w.org.id), roles=["member"], auth_provider="app"
    )
    result = await _execute(
        db_session, w, "get_related_documents", {"document_id": w.id("a")}, principal=broken
    )
    assert result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed


# --- registration, selection and MCP ------------------------------------------------------


async def test_mcp_surface_runs_the_relation_tools(
    db_session: AsyncSession, graph: QueryFakeGraph
) -> None:
    w = await _world(db_session, "a", "b")
    _link(graph, w, "SIMILAR_TO", "a", "b", confidence=0.9)
    result = await _execute(
        db_session,
        w,
        "get_related_documents",
        {"document_id": w.id("a")},
        surface=ToolSurface.mcp,
    )
    assert result.success
    bindings = build_mcp_tool_bindings(internal_specs=build_default_tool_specs())
    related = bindings["get_related_documents"]
    assert related.normalize_arguments({"document_id": w.id("a")}) == {
        "document_id": w.id("a"),
        "limit": 10,
        "offset": 0,
    }
    with pytest.raises(ValueError):
        related.normalize_arguments({"document_id": w.id("a"), "limit": 200})
    explain = bindings["explain_relation"]
    assert (
        explain.normalize_arguments({"from_document_id": w.id("a"), "to_document_id": w.id("b")})[
            "max_hops"
        ]
        == 3
    )
    # Without the specs, the bindings stay optional.
    specs = tuple(
        s
        for s in build_default_tool_specs()
        if s.name not in {"get_related_documents", "explain_relation"}
    )
    assert "explain_relation" not in build_mcp_tool_bindings(internal_specs=specs)


def _selection(**overrides: Any) -> ToolSelectionInput:
    values: dict[str, Any] = {
        "question": "Who owns billing? Who approves refunds? When are invoices sent?",
        "mode": AgentRuntimeMode.auto,
        "scoped_document_count": 0,
        "roles": frozenset({"member"}),
        "spec_max_tokens": settings.agent_tool_spec_max_tokens,
        "enabled_feature_flags": frozenset({"graph_rag"}),
    }
    values.update(overrides)
    return ToolSelectionInput(**values)


def _loop_registry() -> ToolRegistry:
    registry = ToolRegistry(specs=build_default_tool_specs())
    for spec in registry.list_specs():
        if input_schema_for(spec.name) is not None:
            registry.register_handler(tool_name=spec.name, handler=lambda *_: {})
    return registry


async def test_selection_offers_graph_tools_only_with_the_graph_and_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    assert "graph_rag" in flags_to_resolve()
    on = select_tools(_loop_registry(), _selection())
    assert "get_related_documents" in on.tool_names
    off = select_tools(_loop_registry(), _selection(enabled_feature_flags=frozenset()))
    assert off.excluded["get_related_documents"] == "feature_flag"
    assert off.excluded["explain_relation"] == "feature_flag"
    compare = select_tools(_loop_registry(), _selection(mode=AgentRuntimeMode.compare))
    assert "explain_relation" in compare.tool_names
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    # Relations between documents are in PostgreSQL: only the path tool needs Neo4j.
    assert "graph_rag" in flags_to_resolve()
    graph_off = select_tools(_loop_registry(), _selection())
    assert "get_related_documents" in graph_off.tool_names
    assert graph_off.excluded["explain_relation"] == "unavailable"
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    assert "graph_rag" not in flags_to_resolve()
    relations_off = select_tools(_loop_registry(), _selection())
    assert relations_off.excluded["get_related_documents"] == "unavailable"


async def test_handler_rejects_a_principal_without_a_valid_user_id() -> None:
    from app.auth.errors import AuthorizationError

    service = DocumentRelationToolService(session_factory=lambda: None)  # type: ignore[arg-type,return-value]
    principal = AuthenticatedPrincipal(
        user_id="not-a-uuid", organization_id=str(uuid4()), roles=["member"], auth_provider="app"
    )
    call = ToolCall(
        run_id=str(uuid4()),
        tool_name="get_related_documents",
        organization_id=principal.organization_id or "",
        user_id="not-a-uuid",
        arguments={"document_id": str(uuid4())},
    )
    with pytest.raises(AuthorizationError):
        await service.get_related_documents(call, principal)


async def test_handlers_are_only_registered_for_specs_the_registry_holds() -> None:
    specs = tuple(s for s in build_default_tool_specs() if s.name != "explain_relation")
    registry = ToolRegistry(specs=specs)

    register_document_relation_handlers(registry=registry)

    assert registry.get_handler("get_related_documents") is not None
    assert registry.get_handler("explain_relation") is None
    assert not registry.is_allowed("explain_relation")
