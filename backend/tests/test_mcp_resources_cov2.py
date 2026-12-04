"""Coverage round 2 for the MCP resource readers, registry, utils, runtime and prompts."""

from __future__ import annotations

from typing import Any

import pytest

from app.auth.errors import AuthenticationError, AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas import ToolErrorCode
from app.mcp import prompts as mcp_prompts
from app.mcp import resource_reader_documents as docs
from app.mcp import resource_reader_query as query_reader
from app.mcp import resource_registry
from app.mcp import resource_runtime as rt
from app.mcp.rate_limit import MCPRateLimiterUnavailableError, MCPRateLimitExceededError
from app.mcp.resource_reader import MCPResourceReader
from app.mcp.resource_utils import (
    coerce_bounded_int,
    coerce_query,
    decode_optional_uri_text,
    truncate_text,
)
from app.mcp.trust_guard import PayloadTooLarge


def _ok(data: Any, resource: str = "r") -> dict[str, Any]:
    return {"ok": True, "resource": resource, "data": data}


def _scripted(*responses: dict[str, Any]) -> tuple[Any, list[tuple[str, str, dict[str, Any]]]]:
    calls: list[tuple[str, str, dict[str, Any]]] = []
    queue = list(responses)

    async def execute(resource: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        calls.append((resource, tool, args))
        return queue.pop(0)

    return execute, calls


_ERR = {"ok": False, "resource": "x", "error": {"code": "c", "message": "m"}}


# ---- utils ----------------------------------------------------------------------------------


def test_utils_edge_cases() -> None:
    assert decode_optional_uri_text("   ") is None
    assert decode_optional_uri_text("a%20b+c") == "a b c"
    assert coerce_bounded_int(None, default=3, minimum=1, maximum=5) == 3
    assert coerce_bounded_int(True, default=3, minimum=1, maximum=5) == 3
    assert coerce_bounded_int("  ", default=3, minimum=1, maximum=5) == 3
    assert coerce_bounded_int("zz", default=3, minimum=1, maximum=5) == 3
    assert coerce_bounded_int("9", default=3, minimum=1, maximum=5) == 5
    assert coerce_bounded_int(0, default=3, minimum=1, maximum=5) == 1
    assert coerce_bounded_int(1.5, default=3, minimum=1, maximum=5) == 3  # type: ignore[arg-type]
    assert truncate_text(12, max_length=5) is None
    assert truncate_text("a  b\nc", max_length=10) == "a b c"
    assert truncate_text("abcdefghij", max_length=5) == "abcd…"
    assert coerce_query(None) is None
    assert len(coerce_query("x" * 1000) or "") == 320


# ---- documents reader -----------------------------------------------------------------------


async def test_read_documents_error_and_shape_failures() -> None:
    execute, _ = _scripted(_ERR)
    assert await docs.read_documents(execute_resource_tool=execute) == _ERR

    for bad in (_ok("nope"), _ok({"items": "nope"})):
        execute, _ = _scripted(bad)
        result = await docs.read_documents(execute_resource_tool=execute)
        assert result["ok"] is False
        assert result["error"]["code"] == ToolErrorCode.internal_error.value


async def test_read_documents_compacts_items_and_computes_has_more() -> None:
    execute, calls = _scripted(
        _ok(
            {
                "items": [{"document_id": "d1", "filename": "a" * 300, "status": "indexed"}, 5],
                "query": "q",
            }
        )
    )
    result = await docs.read_documents(
        execute_resource_tool=execute, limit=500, offset=-4, query="q", status=" "
    )
    assert calls[0][2]["limit"] == 50
    assert calls[0][2]["offset"] == 0
    assert calls[0][2]["status"] is None
    data = result["data"]
    assert data["total"] == 1
    assert data["has_more"] is False
    assert len(data["items"]) == 1
    assert len(data["items"][0]["filename"]) == 120

    execute, _ = _scripted(_ok({"items": [{"document_id": "d"}], "total": 9}))
    more = await docs.read_documents(execute_resource_tool=execute, offset=2)
    assert more["data"]["has_more"] is True

    execute, _ = _scripted(_ok({"items": [], "total": 9, "has_more": False}))
    explicit = await docs.read_documents(execute_resource_tool=execute)
    assert explicit["data"]["has_more"] is False


async def test_read_document_detail_decodes_id() -> None:
    execute, calls = _scripted(_ok({"document": {}}))
    await docs.read_document_detail(execute_resource_tool=execute, document_id=" d%2D1 ")
    assert calls[0][2] == {"document_id": "d-1"}


async def test_read_document_status_paths() -> None:
    execute, _ = _scripted(_ERR)
    assert (await docs.read_document_status(execute_resource_tool=execute, document_id="d"))[
        "ok"
    ] is False

    for bad in (_ok("x"), _ok({"document": "x"})):
        execute, _ = _scripted(bad)
        result = await docs.read_document_status(execute_resource_tool=execute, document_id="d")
        assert result["error"]["message"] == "Document status payload is unavailable."

    execute, _ = _scripted(
        _ok({"document": {"document_id": "d", "filename": "f", "status": "failed"}})
    )
    result = await docs.read_document_status(execute_resource_tool=execute, document_id="d")
    assert result["resource"] == "documents.status"
    assert result["data"]["status"] == "failed"


async def test_read_document_chunks_paths() -> None:
    detail = _ok({"document": {"filename": "Doc.pdf"}})
    execute, _ = _scripted(_ERR)
    assert (await docs.read_document_chunks(execute_resource_tool=execute, document_id="d"))[
        "ok"
    ] is False

    for bad_detail in (_ok("x"), _ok({"document": []})):
        execute, _ = _scripted(bad_detail)
        result = await docs.read_document_chunks(execute_resource_tool=execute, document_id="d")
        assert result["error"]["message"] == "Document detail payload is unavailable."

    execute, _ = _scripted(detail, _ERR)
    assert (await docs.read_document_chunks(execute_resource_tool=execute, document_id="d"))[
        "ok"
    ] is False

    for bad_chunks in (_ok("x"), _ok({"items": "x"})):
        execute, _ = _scripted(detail, bad_chunks)
        result = await docs.read_document_chunks(execute_resource_tool=execute, document_id="d")
        assert result["error"]["message"] == "Document chunk payload is unavailable."

    chunks = _ok(
        {
            "document_id": "d",
            "status": "indexed",
            "total": 2,
            "items": [{"chunk_id": "c1", "page_number": 2, "preview": "p " * 200}, "skip"],
        }
    )
    execute, calls = _scripted(detail, chunks)
    result = await docs.read_document_chunks(
        execute_resource_tool=execute,
        document_id="d",
        limit=99,
        offset="3",  # type: ignore[arg-type]
    )
    assert calls[1][2] == {"document_id": "d", "limit": 50, "offset": 3}
    item = result["data"]["items"][0]
    assert item["citation"]["chunk_id"] == "c1"
    assert item["citation"]["filename"] == "Doc.pdf"
    assert len(item["preview"]) <= 180
    assert result["data"]["total"] == 2
    assert len(result["data"]["items"]) == 1


# ---- query reader ---------------------------------------------------------------------------


async def test_read_search_context_paths() -> None:
    execute, _ = _scripted(_ERR)
    assert (await query_reader.read_search_context(execute_resource_tool=execute, query="q"))[
        "ok"
    ] is False

    for bad in (_ok("x"), _ok({"items": None})):
        execute, _ = _scripted(bad)
        result = await query_reader.read_search_context(execute_resource_tool=execute, query="q")
        assert result["error"]["message"] == "Search payload is unavailable."

    execute, calls = _scripted(
        _ok({"items": [{"document_id": "d", "filename": "f"}, None], "query": "q"})
    )
    result = await query_reader.read_search_context(
        execute_resource_tool=execute, query="a%20b", limit=0, offset=1
    )
    assert calls[0][2]["query"] == "a b"
    assert calls[0][2]["limit"] == 1
    assert result["data"]["total"] == 1
    assert result["data"]["has_more"] is False

    execute, _ = _scripted(_ok({"items": [], "total": 5, "has_more": True}))
    explicit = await query_reader.read_search_context(execute_resource_tool=execute, query="q")
    assert explicit["data"]["has_more"] is True


async def test_read_citations_paths() -> None:
    execute, _ = _scripted(_ERR)
    assert (await query_reader.read_citations(execute_resource_tool=execute, query="q"))[
        "ok"
    ] is False

    execute, _ = _scripted(_ok("x"))
    bad = await query_reader.read_citations(execute_resource_tool=execute, query="q")
    assert bad["error"]["message"] == "Citation payload is unavailable."

    execute, calls = _scripted(
        _ok(
            {
                "not_found": False,
                "confidence": {"score": 0.5},
                "debug": "nope",
                "citations": [{"chunk_id": "c", "snippet": "s" * 400}, 1],
            }
        )
    )
    result = await query_reader.read_citations(
        execute_resource_tool=execute, query="q", document_id="doc%201", top_k=99, rerank=False
    )
    assert calls[0][2] == {
        "question": "q",
        "document_ids": ["doc 1"],
        "top_k": 10,
        "rerank": False,
    }
    assert len(result["data"]["citations"]) == 1
    assert len(result["data"]["citations"][0]["snippet"]) == 180
    assert result["data"]["retrieval"]["retrieval_count"] is None
    assert result["data"]["document_id"] == "doc 1"

    execute, calls = _scripted(_ok({"citations": "x", "debug": {"selected_count": 2}}))
    result = await query_reader.read_citations(execute_resource_tool=execute, query="q")
    assert calls[0][2]["document_ids"] == []
    assert result["data"]["citations"] == []
    assert result["data"]["retrieval"]["selected_count"] == 2


async def test_reader_facade_delegates_every_resource() -> None:
    execute, calls = _scripted(
        _ok({"items": []}),
        _ok({"document": {}}),
        _ok({"document": {}}),
        _ok({"document": {"filename": "f"}}),
        _ok({"document_id": "d", "items": []}),
        _ok({"items": []}),
        _ok({"citations": []}),
    )
    reader = MCPResourceReader(execute_resource_tool=execute)
    assert (await reader.read_documents(query="x"))["resource"] == "documents.list"
    assert (await reader.read_document_detail(document_id="d"))["ok"] is True
    assert (await reader.read_document_status(document_id="d"))["resource"] == "documents.status"
    chunks = await reader.read_document_chunks(document_id="d", limit=2, offset=1)
    assert chunks["resource"] == "documents.chunks"
    assert (await reader.read_search_context(query="x"))["resource"] == "documents.search"
    assert (await reader.read_citations(query="x"))["resource"] == "documents.citations"
    assert [c[1] for c in calls] == [
        "search_documents",
        "get_document_detail",
        "get_document_detail",
        "get_document_detail",
        "list_document_chunks",
        "search_documents",
        "answer_from_context",
    ]


# ---- registry fallbacks ---------------------------------------------------------------------


def test_register_resource_fallback_chain() -> None:
    seen: list[str] = []

    def handler() -> None:
        return None

    class _Kw:
        def resource(self, *args: Any, **kwargs: Any) -> Any:
            seen.append("kw")
            return lambda h: None

    class _Positional:
        def resource(self, *args: Any, **kwargs: Any) -> Any:
            if not args:
                raise TypeError("needs uri positional")
            seen.append("positional")
            return lambda h: None

    class _Minimal:
        def resource(self, *args: Any, **kwargs: Any) -> Any:
            if kwargs:
                raise TypeError("no kwargs")
            seen.append("minimal")
            return lambda h: None

    for server in (_Kw(), _Positional(), _Minimal()):
        resource_registry._register_resource(
            server, uri="u://x", handler=handler, name="n", description="d"
        )
    assert seen == ["kw", "positional", "minimal"]


async def test_registered_resource_handlers_delegate_to_runtime() -> None:
    handlers: dict[str, Any] = {}
    calls: list[tuple[str, dict[str, Any]]] = []

    class _Server:
        def resource(self, *, uri: str, name: str, description: str) -> Any:
            def deco(fn: Any) -> Any:
                handlers[name] = fn
                return fn

            return deco

    class _Runtime:
        def __getattr__(self, attr: str) -> Any:
            async def _call(**kwargs: Any) -> dict[str, Any]:
                calls.append((attr, kwargs))
                return {"ok": True}

            return _call

    resource_registry.register_mcp_resources(_Server(), runtime=_Runtime())  # type: ignore[arg-type]
    assert set(handlers) == {
        "documents_list",
        "document_detail",
        "document_status",
        "document_chunks",
        "search_documents_context",
        "search_citations",
    }
    await handlers["documents_list"]()
    await handlers["document_detail"]("d1")
    await handlers["document_status"]("d1")
    await handlers["document_chunks"]("d1", 5, 1)
    await handlers["search_documents_context"]("q")
    await handlers["search_citations"]("q", "d1", 3, False)
    assert [name for name, _ in calls] == [
        "read_documents",
        "read_document_detail",
        "read_document_status",
        "read_document_chunks",
        "read_search_context",
        "read_citations",
    ]
    assert calls[3][1] == {"document_id": "d1", "limit": 5, "offset": 1}


def test_register_mcp_resources_builds_default_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[bool] = []
    monkeypatch.setattr(
        resource_registry, "build_mcp_resource_runtime", lambda: built.append(True) or object()
    )

    class _Server:
        def resource(self, **_: Any) -> Any:
            return lambda fn: fn

    resource_registry.register_mcp_resources(_Server())
    assert built == [True]


# ---- runtime --------------------------------------------------------------------------------


def _principal(org: str | None = "org-1") -> Any:
    return AuthenticatedPrincipal(
        user_id="user-1", organization_id=org, email=None, roles=["viewer"], auth_provider="app"
    )


@pytest.fixture
def resource_runtime(monkeypatch: pytest.MonkeyPatch) -> rt.MCPResourceRuntime:
    monkeypatch.setattr(settings, "feature_enable_mcp", True)
    monkeypatch.setattr(rt, "get_http_headers_from_context", lambda: {})
    return rt.MCPResourceRuntime()


def _principal_resolver(monkeypatch: pytest.MonkeyPatch, principal: Any) -> None:
    async def _resolve(_: dict[str, str]) -> Any:
        return principal

    monkeypatch.setattr(rt, "resolve_mcp_principal", _resolve)


async def test_resource_runtime_disabled_and_unregistered(
    resource_runtime: rt.MCPResourceRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    unregistered = await resource_runtime._execute_resource_tool("documents.x", "nope", {})
    assert unregistered["error"]["code"] == ToolErrorCode.tool_unavailable.value
    assert "not registered" in unregistered["error"]["message"]
    monkeypatch.setattr(settings, "feature_enable_mcp", False)
    disabled = await resource_runtime._execute_resource_tool("documents.x", "search_documents", {})
    assert "disabled" in disabled["error"]["message"]


async def test_resource_runtime_principal_failures(
    resource_runtime: rt.MCPResourceRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _authz(_: dict[str, str]) -> Any:
        raise AuthorizationError("x")

    monkeypatch.setattr(rt, "resolve_mcp_principal", _authz)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert "not authorized" in result["error"]["message"]

    async def _authn(_: dict[str, str]) -> Any:
        raise AuthenticationError("x")

    monkeypatch.setattr(rt, "resolve_mcp_principal", _authn)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert "Authentication failed" in result["error"]["message"]

    _principal_resolver(monkeypatch, _principal(org=None))
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert "No active organization" in result["error"]["message"]


async def test_resource_runtime_policy_capability_and_rate_limit(
    resource_runtime: rt.MCPResourceRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    _principal_resolver(monkeypatch, _principal())

    async def _no_policy(_o: str) -> None:
        return None

    monkeypatch.setattr(rt, "load_org_mcp_policy", _no_policy)

    def _deny(**_: Any) -> None:
        raise AuthorizationError("x")

    monkeypatch.setattr(rt, "enforce_org_mcp_resource_policy", _deny)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert "organization policy" in result["error"]["message"]

    monkeypatch.setattr(rt, "enforce_org_mcp_resource_policy", lambda **_: None)
    monkeypatch.setattr(rt, "ensure_mcp_tool_capability", _deny)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert "capability is not authorized" in result["error"]["message"]

    monkeypatch.setattr(rt, "ensure_mcp_tool_capability", lambda **_: None)

    async def _limited(**_: Any) -> None:
        raise MCPRateLimitExceededError(retry_after_seconds=1, limit=1, remaining=0)

    monkeypatch.setattr(rt, "enforce_mcp_rate_limit", _limited)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert result["error"]["code"] == ToolErrorCode.rate_limit_exceeded.value

    async def _unavailable(**_: Any) -> None:
        raise MCPRateLimiterUnavailableError("x")

    monkeypatch.setattr(rt, "enforce_mcp_rate_limit", _unavailable)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert result["error"]["code"] == ToolErrorCode.rate_limiter_unavailable.value


async def test_resource_runtime_execution_outcomes(
    resource_runtime: rt.MCPResourceRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.agents.schemas import ToolError, ToolResult

    _principal_resolver(monkeypatch, _principal())

    async def _no_policy(_o: str) -> None:
        return None

    async def _noop(**_: Any) -> None:
        return None

    monkeypatch.setattr(rt, "load_org_mcp_policy", _no_policy)
    monkeypatch.setattr(rt, "enforce_mcp_rate_limit", _noop)
    outcome: dict[str, Any] = {}

    async def _exec(**kwargs: Any) -> ToolResult:
        call = kwargs["call"]
        return ToolResult(call_id=call.call_id, tool_name=call.tool_name, latency_ms=1, **outcome)

    monkeypatch.setattr(resource_runtime._executor, "execute", _exec)

    outcome.update(success=False, output=None, error=None)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert result["error"]["code"] == ToolErrorCode.internal_error.value
    assert "failed unexpectedly" in result["error"]["message"]

    outcome["error"] = ToolError(
        code=ToolErrorCode.validation_failed, safe_message="bad input", retryable=False
    )
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert result["error"] == {
        "code": "validation_failed",
        "message": "bad input",
        "request_id": result["error"]["request_id"],
    }

    outcome.update(success=True, output={"items": []}, error=None)

    def _too_big(**_: Any) -> dict[str, Any]:
        raise PayloadTooLarge(size=2, limit=1, direction="response")

    monkeypatch.setattr(rt, "apply_org_mcp_output_policy", _too_big)
    result = await resource_runtime._execute_resource_tool("d", "search_documents", {})
    assert result["error"]["code"] == ToolErrorCode.budget_exceeded.value


async def test_resource_runtime_facade_and_cached_builder(
    resource_runtime: rt.MCPResourceRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []

    class _Reader:
        def __getattr__(self, attr: str) -> Any:
            async def _call(**_: Any) -> dict[str, Any]:
                seen.append(attr)
                return {"ok": True}

            return _call

    resource_runtime._reader = _Reader()  # type: ignore[assignment]
    await resource_runtime.read_documents()
    await resource_runtime.read_document_detail(document_id="d")
    await resource_runtime.read_document_status(document_id="d")
    await resource_runtime.read_document_chunks(document_id="d")
    await resource_runtime.read_search_context(query="q")
    await resource_runtime.read_citations(query="q")
    assert seen == [
        "read_documents",
        "read_document_detail",
        "read_document_status",
        "read_document_chunks",
        "read_search_context",
        "read_citations",
    ]
    rt.build_mcp_resource_runtime.cache_clear()
    try:
        assert rt.build_mcp_resource_runtime() is rt.build_mcp_resource_runtime()
    finally:
        rt.build_mcp_resource_runtime.cache_clear()


# ---- prompts --------------------------------------------------------------------------------


def _prompt_runtime(
    monkeypatch: pytest.MonkeyPatch, principal: Any
) -> mcp_prompts.MCPPromptRuntime:
    monkeypatch.setattr(settings, "feature_enable_mcp", True)
    monkeypatch.setattr(mcp_prompts, "get_http_headers_from_context", lambda: {})

    async def _resolve(_: dict[str, str]) -> Any:
        return principal

    async def _no_policy(_o: str) -> None:
        return None

    async def _noop(**_: Any) -> None:
        return None

    monkeypatch.setattr(mcp_prompts, "resolve_mcp_principal", _resolve)
    monkeypatch.setattr(mcp_prompts, "load_org_mcp_policy", _no_policy)
    monkeypatch.setattr(mcp_prompts, "enforce_mcp_rate_limit", _noop)
    monkeypatch.setattr(settings, "mcp_capabilities_viewer", ["documents.read", "chat.answer"])
    return mcp_prompts.MCPPromptRuntime()


async def test_prompt_runtime_renders_every_template(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = _prompt_runtime(monkeypatch, _principal())
    monkeypatch.setattr(
        mcp_prompts,
        "derive_mcp_capabilities",
        lambda principal, org_policy=None: {
            "documents.read",
            "documents.summary.read",
            "documents.compare.read",
            "chat.answer",
        },
    )
    summarize = await runtime.build_prompt(
        prompt_name="summarize_workflow", arguments={"document_id": "d1"}
    )
    assert "Document ID: d1" in summarize
    compare = await runtime.build_prompt(
        prompt_name="compare_workflow", arguments={"document_ids": ["a", "b"]}
    )
    assert "Document IDs: a, b" in compare
    obligations = await runtime.build_prompt(
        prompt_name="obligations_action_items",
        arguments={"document_ids": ["a"], "jurisdiction": "DE", "query": "dates"},
    )
    assert "Document scope: a" in obligations
    assert "Jurisdiction context: DE" in obligations
    default_obl = await runtime.build_prompt(prompt_name="obligations_action_items")
    assert "all accessible indexed documents" in default_obl
    assert "Jurisdiction context: unspecified" in default_obl
    evidence = await runtime.build_prompt(
        prompt_name="evidence_lookup", arguments={"claim": "c", "document_ids": ["x"]}
    )
    assert "Document scope: x" in evidence
    assert "top_k: 5" in evidence
    qa = await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": "q"})
    assert "Question: q" in qa


async def test_prompt_runtime_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = _prompt_runtime(monkeypatch, _principal())
    with pytest.raises(ValueError, match="not registered"):
        await runtime.build_prompt(prompt_name="missing")
    with pytest.raises(ValueError, match="failed validation"):
        await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": ""})

    monkeypatch.setattr(settings, "feature_enable_mcp", False)
    with pytest.raises(RuntimeError, match="disabled"):
        await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": "q"})
    monkeypatch.setattr(settings, "feature_enable_mcp", True)

    async def _authn(_: dict[str, str]) -> Any:
        raise AuthenticationError("raw")

    monkeypatch.setattr(mcp_prompts, "resolve_mcp_principal", _authn)
    with pytest.raises(AuthenticationError, match="Authentication failed for MCP prompt"):
        await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": "q"})

    async def _authz(_: dict[str, str]) -> Any:
        raise AuthorizationError("raw")

    monkeypatch.setattr(mcp_prompts, "resolve_mcp_principal", _authz)
    with pytest.raises(AuthorizationError, match="not authorized for this prompt"):
        await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": "q"})


async def test_prompt_runtime_org_capability_and_rate_limit_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _prompt_runtime(monkeypatch, _principal(org=None))
    with pytest.raises(AuthorizationError, match="No active organization"):
        await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": "q"})

    runtime = _prompt_runtime(monkeypatch, _principal())
    monkeypatch.setattr(settings, "mcp_capabilities_viewer", ["documents.read"])
    with pytest.raises(AuthorizationError, match="capability is not authorized"):
        await runtime.build_prompt(prompt_name="obligations_action_items")

    monkeypatch.setattr(settings, "mcp_capabilities_viewer", ["documents.read", "chat.answer"])

    async def _limited(**_: Any) -> None:
        raise MCPRateLimitExceededError(retry_after_seconds=1, limit=1, remaining=0)

    monkeypatch.setattr(mcp_prompts, "enforce_mcp_rate_limit", _limited)
    with pytest.raises(RuntimeError, match="rate limit exceeded"):
        await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": "q"})

    async def _unavailable(**_: Any) -> None:
        raise MCPRateLimiterUnavailableError("x")

    monkeypatch.setattr(mcp_prompts, "enforce_mcp_rate_limit", _unavailable)
    with pytest.raises(RuntimeError, match="rate limiter unavailable"):
        await runtime.build_prompt(prompt_name="grounded_qa", arguments={"query": "q"})


def test_register_prompt_fallback_chain() -> None:
    seen: list[str] = []

    def make(accepted: Any) -> Any:
        class _Server:
            def prompt(self, *args: Any, **kwargs: Any) -> Any:
                shape = (len(args), tuple(sorted(kwargs)))
                if shape != accepted:
                    raise TypeError("unsupported")
                seen.append(repr(accepted))
                return lambda h: None

        return _Server()

    shapes = [
        (0, ("description", "name")),
        (1, ("description",)),
        (0, ("name",)),
        (1, ()),
    ]
    for accepted in shapes:
        mcp_prompts._register_prompt(
            make(accepted), name="n", description="d", handler=lambda: None
        )
    assert seen == [repr(shape) for shape in shapes]


async def test_register_mcp_prompts_handlers_use_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers: dict[str, Any] = {}

    class _Server:
        def prompt(self, *, name: str, description: str) -> Any:
            def deco(fn: Any) -> Any:
                handlers[name] = fn
                return fn

            return deco

    class _Runtime(mcp_prompts.MCPPromptRuntime):
        async def build_prompt(self, *, prompt_name: str, arguments: Any = None) -> str:
            return f"{prompt_name}:{arguments}"

    mcp_prompts.register_mcp_prompts(_Server(), runtime=_Runtime())
    assert handlers["grounded_qa"].__name__ == "prompt_grounded_qa"
    assert await handlers["evidence_lookup"]({"a": 1}) == "evidence_lookup:{'a': 1}"

    built: list[bool] = []
    monkeypatch.setattr(
        mcp_prompts, "build_mcp_prompt_runtime", lambda: built.append(True) or _Runtime()
    )
    mcp_prompts.register_mcp_prompts(_Server())
    assert built == [True]
    monkeypatch.undo()
    mcp_prompts.build_mcp_prompt_runtime.cache_clear()
    assert mcp_prompts.build_mcp_prompt_runtime() is mcp_prompts.build_mcp_prompt_runtime()


async def test_truncated_pages_expose_paging_and_truncation() -> None:
    cut = {"truncated": True, "omitted_items": 3}
    execute, _ = _scripted(
        _ok({"items": [], "total": 9, "has_more": True, "next_offset": 4, "truncation": cut})
    )
    listing = await MCPResourceReader(execute_resource_tool=execute).read_documents(limit=5)
    assert listing["data"]["next_offset"] == 4
    assert listing["data"]["truncation"] == cut

    execute, _ = _scripted(
        _ok({"document": {"filename": "f"}}),
        _ok(
            {
                "document_id": "d",
                "items": [],
                "total": 9,
                "has_more": True,
                "next_offset": 2,
                "truncation": cut,
            }
        ),
    )
    chunks = await MCPResourceReader(execute_resource_tool=execute).read_document_chunks(
        document_id="d", limit=5
    )
    assert chunks["data"]["has_more"] is True
    assert chunks["data"]["next_offset"] == 2
    assert chunks["data"]["truncation"] == cut
