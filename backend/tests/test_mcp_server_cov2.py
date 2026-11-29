"""Coverage round 2 for app.mcp.server, auth, main, rate_limit and tool_catalog."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.auth.errors import AuthenticationError, AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.core.config import Environment, MCPTransport, RateLimitRedisFailureMode, settings
from app.domains.agents.schemas import ToolCall, ToolErrorCode, ToolResult
from app.mcp import auth as mcp_auth
from app.mcp import rate_limit as mcp_rate_limit
from app.mcp import server as mcp_server
from app.mcp.main import _validate_transport_override
from app.mcp.rate_limit import MCPRateLimiterUnavailableError, MCPRateLimitExceededError
from app.mcp.server import MCPToolRuntime
from app.mcp.tool_catalog import build_mcp_tool_bindings
from app.mcp.trust_guard import PayloadTooLarge


def _principal(org: str | None = "org-1", roles: list[str] | None = None) -> Any:
    return AuthenticatedPrincipal(
        user_id="user-1",
        organization_id=org,
        email="u@example.com",
        roles=roles or ["viewer"],
        auth_provider="app",
    )


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> MCPToolRuntime:
    monkeypatch.setattr(settings, "feature_enable_mcp", True)
    monkeypatch.setattr("app.mcp.server.get_http_headers_from_context", lambda: {})
    return MCPToolRuntime()


def _use_principal(monkeypatch: pytest.MonkeyPatch, principal: Any) -> None:
    async def _resolve(_: dict[str, str]) -> Any:
        return principal

    monkeypatch.setattr("app.mcp.server.resolve_mcp_principal", _resolve)


# ---- server helpers -------------------------------------------------------------------------


def test_openai_config_ready_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_embeddings", False)
    monkeypatch.setattr(settings, "feature_enable_llm", False)
    monkeypatch.setattr(settings, "feature_enable_evaluations", False)
    assert mcp_server._openai_config_ready() == (True, None)
    monkeypatch.setattr(settings, "feature_enable_llm", True)
    monkeypatch.setattr(settings, "openai_api_key", None)
    assert mcp_server._openai_config_ready() == (False, "openai_api_key_missing")
    monkeypatch.setattr(settings, "openai_api_key", "sk-x")
    assert mcp_server._openai_config_ready() == (True, None)


def test_check_qdrant_direct_success_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []

    class _Client:
        def __init__(self, fail: bool) -> None:
            self.fail = fail

        def get_collections(self) -> None:
            if self.fail:
                raise RuntimeError("down")

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr("app.clients.factory.create_qdrant_client", lambda _s: _Client(False))
    assert mcp_server._check_qdrant_direct() is True
    monkeypatch.setattr("app.clients.factory.create_qdrant_client", lambda _s: _Client(True))
    assert mcp_server._check_qdrant_direct() is False
    assert closed == [True, True]

    def _boom(_s: Any) -> None:
        raise RuntimeError("no client")

    monkeypatch.setattr("app.clients.factory.create_qdrant_client", _boom)
    assert mcp_server._check_qdrant_direct() is False


async def test_readiness_payload_degraded_and_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _db_down() -> bool:
        return False

    async def _db_up() -> bool:
        return True

    monkeypatch.setattr(settings, "feature_enable_mcp", False)
    monkeypatch.setattr(settings, "feature_enable_llm", True)
    monkeypatch.setattr(settings, "openai_api_key", None)
    monkeypatch.setattr(mcp_server, "check_database_health", _db_down)
    monkeypatch.setattr(mcp_server, "_check_qdrant_direct", lambda: False)

    def _no_sdk() -> Any:
        raise mcp_server.MCPSDKUnavailableError("missing")

    monkeypatch.setattr(mcp_server, "load_fastmcp_class", _no_sdk)
    status, body = await mcp_server._readiness_payload()
    assert status == 503
    assert body["status"] == "degraded"
    assert set(body["failed_dependencies"]) == {
        "feature_flag",
        "mcp_sdk",
        "database",
        "qdrant",
        "openai_config",
    }
    assert body["dependencies"]["openai_config"]["detail"] == "openai_api_key_missing"

    monkeypatch.setattr(settings, "feature_enable_mcp", True)
    monkeypatch.setattr(settings, "feature_enable_llm", False)
    monkeypatch.setattr(settings, "feature_enable_embeddings", False)
    monkeypatch.setattr(settings, "feature_enable_evaluations", False)
    monkeypatch.setattr(mcp_server, "check_database_health", _db_up)
    monkeypatch.setattr(mcp_server, "_check_qdrant_direct", lambda: True)
    monkeypatch.setattr(mcp_server, "load_fastmcp_class", lambda: object)
    status, body = await mcp_server._readiness_payload()
    assert status == 200
    assert body["status"] == "ok"
    assert body["failed_dependencies"] == []


# ---- execute_tool branches -----------------------------------------------------------------


async def test_execute_tool_unknown_tool(runtime: MCPToolRuntime) -> None:
    payload = await runtime.execute_tool(tool_name="nope", arguments=None)
    assert payload["success"] is False
    assert payload["error"]["code"] == ToolErrorCode.tool_unavailable.value
    assert "not registered" in payload["error"]["safe_message"]


async def test_execute_tool_mapped_internal_missing(
    runtime: MCPToolRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(runtime._registry, "get_spec", lambda _n: None)
    payload = await runtime.execute_tool(tool_name="search_documents", arguments={})
    assert payload["error"]["code"] == ToolErrorCode.tool_unavailable.value
    assert "Mapped internal tool" in payload["error"]["safe_message"]


async def test_execute_tool_authorization_error_from_principal(
    runtime: MCPToolRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _raise(_: dict[str, str]) -> Any:
        raise AuthorizationError("nope")

    monkeypatch.setattr("app.mcp.server.resolve_mcp_principal", _raise)
    payload = await runtime.execute_tool(tool_name="search_documents", arguments={"query": "x"})
    assert payload["error"]["code"] == ToolErrorCode.authorization_failed.value
    assert "not authorized" in payload["error"]["safe_message"]


async def test_execute_tool_requires_organization(
    runtime: MCPToolRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_principal(monkeypatch, _principal(org=None))
    payload = await runtime.execute_tool(tool_name="search_documents", arguments={"query": "x"})
    assert payload["error"]["code"] == ToolErrorCode.authorization_failed.value
    assert "No active organization" in payload["error"]["safe_message"]


async def test_execute_tool_org_policy_denials(
    runtime: MCPToolRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_principal(monkeypatch, _principal())

    async def _policy(_org: str) -> None:
        return None

    monkeypatch.setattr("app.mcp.server.load_org_mcp_policy", _policy)

    def _deny(**_: Any) -> None:
        raise AuthorizationError("denied")

    monkeypatch.setattr("app.mcp.server.enforce_org_mcp_tool_policy", _deny)
    payload = await runtime.execute_tool(tool_name="search_documents", arguments={"query": "x"})
    assert payload["error"]["code"] == ToolErrorCode.authorization_failed.value
    assert "organization policy" in payload["error"]["safe_message"]

    def _big(**_: Any) -> None:
        raise PayloadTooLarge(size=2, limit=1, direction="request")

    monkeypatch.setattr("app.mcp.server.enforce_org_mcp_tool_policy", _big)
    payload = await runtime.execute_tool(tool_name="search_documents", arguments={"query": "x"})
    assert payload["error"]["code"] == ToolErrorCode.budget_exceeded.value
    assert "input exceeded" in payload["error"]["safe_message"]


async def test_execute_tool_output_policy_too_large(
    runtime: MCPToolRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_principal(monkeypatch, _principal())

    async def _noop(**_: Any) -> None:
        return None

    async def _exec(**kwargs: Any) -> ToolResult:
        call: ToolCall = kwargs["call"]
        return ToolResult(
            call_id=call.call_id,
            tool_name=call.tool_name,
            success=True,
            output={"items": [], "total": 0},
            error=None,
            latency_ms=1,
        )

    def _too_big(**_: Any) -> dict[str, Any]:
        raise PayloadTooLarge(size=2, limit=1, direction="request")

    monkeypatch.setattr("app.mcp.server.enforce_mcp_rate_limit", _noop)
    monkeypatch.setattr(runtime._executor, "execute", _exec)
    monkeypatch.setattr("app.mcp.server.apply_org_mcp_output_policy", _too_big)
    payload = await runtime.execute_tool(tool_name="search_documents", arguments={"query": "x"})
    assert payload["success"] is False
    assert payload["error"]["code"] == ToolErrorCode.budget_exceeded.value
    assert "output exceeded" in payload["error"]["safe_message"]


async def test_execute_tool_failure_result_is_passed_through(
    runtime: MCPToolRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_principal(monkeypatch, _principal())

    async def _noop(**_: Any) -> None:
        return None

    async def _exec(**kwargs: Any) -> ToolResult:
        call: ToolCall = kwargs["call"]
        return ToolResult(
            call_id=call.call_id,
            tool_name=call.tool_name,
            success=False,
            output=None,
            error=None,
            latency_ms=1,
        )

    monkeypatch.setattr("app.mcp.server.enforce_mcp_rate_limit", _noop)
    monkeypatch.setattr(runtime._executor, "execute", _exec)
    payload = await runtime.execute_tool(tool_name="search_documents", arguments={"query": "x"})
    assert payload["success"] is False
    assert payload["tool_name"] == "search_documents"
    assert payload["output"] is None


# ---- registration and runners --------------------------------------------------------------


def test_register_tools_falls_back_to_positional_decorator(runtime: MCPToolRuntime) -> None:
    registered: list[tuple[str, str]] = []

    class _Server:
        def tool(self, *args: Any, **kwargs: Any) -> Any:
            if not args:

                def _first(_handler: Any) -> Any:
                    raise TypeError("decorator form unsupported")

                return _first
            registered.append((kwargs["name"], args[0].__name__))
            return args[0]

    mcp_server._register_tools(_Server(), runtime)
    names = {name for name, _ in registered}
    assert "search_documents" in names
    assert all(handler.startswith("tool_") for _, handler in registered)


async def test_registered_tool_handler_delegates_to_runtime(
    runtime: MCPToolRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    handlers: dict[str, Any] = {}

    class _Server:
        def tool(self, *, name: str, description: str) -> Any:
            def _decorate(fn: Any) -> Any:
                handlers[name] = fn
                return fn

            return _decorate

    seen: dict[str, Any] = {}

    async def _fake_execute(*, tool_name: str, arguments: Any) -> dict[str, Any]:
        seen.update(tool_name=tool_name, arguments=arguments)
        return {"success": True}

    monkeypatch.setattr(runtime, "execute_tool", _fake_execute)
    mcp_server._register_tools(_Server(), runtime)
    assert await handlers["search_documents"]({"query": "q"}) == {"success": True}
    assert seen == {"tool_name": "search_documents", "arguments": {"query": "q"}}
    assert "arguments" in (handlers["search_documents"].__doc__ or "")


def test_build_mcp_server_wires_tools_resources_and_prompts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    class _FastMCP:
        def __init__(self, name: str) -> None:
            calls.append(f"init:{name}")

    mcp_server.build_mcp_server.cache_clear()
    mcp_server._build_mcp_tool_runtime.cache_clear()
    monkeypatch.setattr(mcp_server, "load_fastmcp_class", lambda: _FastMCP)
    monkeypatch.setattr(mcp_server, "_register_tools", lambda s, r: calls.append("tools"))
    monkeypatch.setattr(mcp_server, "register_mcp_resources", lambda s: calls.append("res"))
    monkeypatch.setattr(mcp_server, "register_mcp_prompts", lambda s: calls.append("prompts"))
    try:
        server = mcp_server.build_mcp_server()
        assert isinstance(server, _FastMCP)
        assert calls == [f"init:{settings.mcp_server_name}", "tools", "res", "prompts"]
    finally:
        mcp_server.build_mcp_server.cache_clear()
        mcp_server._build_mcp_tool_runtime.cache_clear()


def test_run_stdio_server_guards_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_mcp", False)
    with pytest.raises(RuntimeError, match="disabled"):
        mcp_server.run_stdio_server()

    ran: list[str] = []

    class _Server:
        def run(self, *, transport: str) -> None:
            ran.append(transport)

    monkeypatch.setattr(settings, "feature_enable_mcp", True)
    monkeypatch.setattr(settings, "mcp_transport", MCPTransport.streamable_http)
    monkeypatch.setattr(mcp_server, "build_mcp_server", lambda: _Server())
    mcp_server.run_stdio_server()
    assert ran == ["stdio"]


def test_run_streamable_http_server_guards_and_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_mcp", False)
    with pytest.raises(RuntimeError, match="disabled"):
        mcp_server.run_streamable_http_server()

    captured: dict[str, Any] = {}
    monkeypatch.setattr(settings, "feature_enable_mcp", True)
    monkeypatch.setattr(mcp_server, "create_mcp_http_app", lambda: "app-object")
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: captured.update(app=app, **kw))
    mcp_server.run_streamable_http_server()
    assert captured["app"] == "app-object"
    assert captured["host"] == settings.mcp_http_host
    assert captured["port"] == settings.mcp_http_port
    assert captured["log_level"] == settings.log_level.lower()


# ---- auth ----------------------------------------------------------------------------------


async def test_resolve_mcp_principal_bearer_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "mcp_transport", MCPTransport.streamable_http)
    monkeypatch.setattr(settings, "mcp_require_bearer_auth", True)
    seen: dict[str, Any] = {}

    class _Provider:
        async def authenticate(self, request: Any, session: Any) -> Any:
            seen["auth"] = request.headers["authorization"]
            seen["rid"] = request.state.request_id
            seen["session"] = session
            return _principal()

    class _Session:
        async def __aenter__(self) -> str:
            return "session"

        async def __aexit__(self, *_: Any) -> None:
            return None

    monkeypatch.setattr(mcp_auth, "SessionLocal", lambda: _Session())
    monkeypatch.setattr(mcp_auth, "get_auth_provider", lambda: _Provider())
    principal = await mcp_auth.resolve_mcp_principal({"Authorization": "Bearer abc"})
    assert principal.user_id == "user-1"
    assert seen["auth"] == "Bearer abc"
    assert seen["session"] == "session"
    assert seen["rid"]


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("mcp_dev_principal_user_id", None, "user id"),
        ("mcp_dev_principal_organization_id", None, "organization id"),
        ("mcp_dev_principal_roles", [], "roles"),
    ],
)
async def test_dev_principal_requires_configuration(
    monkeypatch: pytest.MonkeyPatch, field: str, value: Any, message: str
) -> None:
    monkeypatch.setattr(settings, "environment", Environment.test)
    monkeypatch.setattr(settings, "mcp_transport", MCPTransport.stdio)
    monkeypatch.setattr(settings, "mcp_dev_principal_user_id", "u")
    monkeypatch.setattr(settings, "mcp_dev_principal_organization_id", "o")
    monkeypatch.setattr(settings, "mcp_dev_principal_roles", ["viewer"])
    monkeypatch.setattr(settings, field, value)
    with pytest.raises(AuthenticationError, match=message):
        await mcp_auth.resolve_mcp_principal({})


# ---- main ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("mcp_dev_principal_user_id", None),
        ("mcp_dev_principal_organization_id", None),
        ("mcp_dev_principal_roles", []),
    ],
)
def test_validate_transport_override_stdio_needs_dev_principal(
    monkeypatch: pytest.MonkeyPatch, field: str, value: Any
) -> None:
    monkeypatch.setattr(settings, "environment", Environment.test)
    monkeypatch.setattr(settings, "mcp_dev_principal_user_id", "u")
    monkeypatch.setattr(settings, "mcp_dev_principal_organization_id", "o")
    monkeypatch.setattr(settings, "mcp_dev_principal_roles", ["viewer"])
    assert _validate_transport_override(MCPTransport.stdio) is True
    monkeypatch.setattr(settings, field, value)
    assert _validate_transport_override(MCPTransport.stdio) is False


def test_main_module_entrypoint_returns_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    monkeypatch.setattr(settings, "feature_enable_mcp", False)
    with pytest.raises(SystemExit) as exc:
        runpy.run_module("app.mcp.main", run_name="__main__")
    assert exc.value.code == 2


# ---- rate limit ----------------------------------------------------------------------------


async def test_rate_limit_disabled_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "mcp_rate_limit_enabled", False)
    await mcp_rate_limit.enforce_mcp_rate_limit(principal=_principal(), tool_name="t")


def _enable_rate_limit(monkeypatch: pytest.MonkeyPatch, mode: RateLimitRedisFailureMode) -> None:
    monkeypatch.setattr(settings, "mcp_rate_limit_enabled", True)
    monkeypatch.setattr(type(settings), "is_rate_limit_active", property(lambda _s: True))
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", mode)


async def test_rate_limit_redis_missing_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_rate_limit.redis_module, "redis_client", None)
    _enable_rate_limit(monkeypatch, RateLimitRedisFailureMode.closed)
    with pytest.raises(MCPRateLimiterUnavailableError):
        await mcp_rate_limit.enforce_mcp_rate_limit(principal=_principal(), tool_name="t")
    _enable_rate_limit(monkeypatch, RateLimitRedisFailureMode.open)
    await mcp_rate_limit.enforce_mcp_rate_limit(principal=_principal(org=None), tool_name="t")


async def test_rate_limit_check_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_rate_limit.redis_module, "redis_client", object())
    _enable_rate_limit(monkeypatch, RateLimitRedisFailureMode.closed)
    keys: list[str] = []

    async def _allowed(_r: Any, *, user_key: str, **_: Any) -> Any:
        keys.append(user_key)
        return SimpleNamespace(allowed=True, remaining=3, retry_after_seconds=0)

    monkeypatch.setattr(mcp_rate_limit.sliding_window, "check", _allowed)
    await mcp_rate_limit.enforce_mcp_rate_limit(principal=_principal(), tool_name="t")
    assert keys == ["rate_limit:v2:{org:org-1}:mcp:tool:t:user:user-1"]

    async def _denied(_r: Any, **_: Any) -> Any:
        return SimpleNamespace(allowed=False, remaining=0, retry_after_seconds=9)

    monkeypatch.setattr(mcp_rate_limit.sliding_window, "check", _denied)
    with pytest.raises(MCPRateLimitExceededError) as exc:
        await mcp_rate_limit.enforce_mcp_rate_limit(principal=_principal(), tool_name="t")
    assert exc.value.retry_after_seconds == 9
    assert exc.value.remaining == 0

    async def _error(_r: Any, **_: Any) -> Any:
        raise ConnectionError("redis down")

    monkeypatch.setattr(mcp_rate_limit.sliding_window, "check", _error)
    with pytest.raises(MCPRateLimiterUnavailableError):
        await mcp_rate_limit.enforce_mcp_rate_limit(principal=_principal(), tool_name="t")
    _enable_rate_limit(monkeypatch, RateLimitRedisFailureMode.open)
    await mcp_rate_limit.enforce_mcp_rate_limit(principal=_principal(), tool_name="t")


# ---- tool catalog --------------------------------------------------------------------------


def test_tool_catalog_binding_helpers(runtime: MCPToolRuntime) -> None:
    assert runtime.registry.get_spec("search_documents") is not None
    binding = runtime.bindings["search_documents"]
    assert binding.normalize_output(None) is None
    assert binding.normalize_output({"a": 1}) == {"a": 1}
    assert "properties" in binding.arguments_schema
    with pytest.raises(ValueError, match="missing internal ToolSpec"):
        build_mcp_tool_bindings(internal_specs=())
