"""Coverage for the external MCP HTTP client (URL validation, RPC, parsing)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.core.config import Environment, MCPExternalServerSettings, settings
from app.domains.agents.services.external_mcp import http_client as module
from app.domains.agents.services.external_mcp.http_client import (
    ExternalMCPHTTPClient,
    _validate_external_mcp_url,
)
from app.domains.agents.services.external_mcp.types import (
    ExternalMCPClientError,
    ExternalMCPProtocolError,
    ExternalMCPRemoteError,
)

_REAL_CLIENT = httpx.AsyncClient


def _server(**overrides: Any) -> MCPExternalServerSettings:
    data: dict[str, Any] = {
        "server_id": "acme",
        "base_url": "http://mcp.example.com/mcp",
        "allow_tools": ["ping"],
    }
    data.update(overrides)
    return MCPExternalServerSettings.model_validate(data)


def _patch_transport(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    real = _REAL_CLIENT

    def factory(**kwargs: Any) -> httpx.AsyncClient:
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)


def _rpc(result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": "1", "result": result}


def test_validate_url_rejects_missing_host_and_loopback_in_prod(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ExternalMCPClientError, match="invalid base_url hostname"):
        _validate_external_mcp_url("http:///path", server_id="x")

    monkeypatch.setattr(settings, "environment", Environment.production)
    with pytest.raises(ExternalMCPClientError, match="loopback hosts"):
        _validate_external_mcp_url("https://localhost/mcp", server_id="x")
    # DNS names pass through the IP checks.
    _validate_external_mcp_url("https://mcp.example.com/mcp", server_id="x")


def test_auth_headers_variants() -> None:
    assert ExternalMCPHTTPClient(server=_server())._auth_headers() == {}
    assert ExternalMCPHTTPClient(server=_server()).server_id == "acme"

    bearer = _server(auth_type="bearer", auth_token="tok")
    assert ExternalMCPHTTPClient(server=bearer)._auth_headers() == {"authorization": "Bearer tok"}

    header = _server(auth_type="header", auth_header_name="x-key", auth_header_value="v")
    assert ExternalMCPHTTPClient(server=header)._auth_headers() == {"x-key": "v"}

    # Validation normally blocks incomplete auth config; bypass it to hit the guards.
    no_token = ExternalMCPHTTPClient(server=_server())
    no_token._server = no_token._server.model_copy(update={"auth_type": "bearer"})
    with pytest.raises(ExternalMCPClientError, match="auth_token is required"):
        no_token._auth_headers()
    no_header = ExternalMCPHTTPClient(server=_server())
    no_header._server = no_header._server.model_copy(update={"auth_type": "header"})
    with pytest.raises(ExternalMCPClientError, match="auth_header_name"):
        no_header._auth_headers()

    unsupported = ExternalMCPHTTPClient(server=_server())
    unsupported._server = unsupported._server.model_copy(update={"auth_type": "weird"})
    with pytest.raises(ExternalMCPClientError, match="Unsupported"):
        unsupported._auth_headers()


async def test_discover_and_call_tool_happy_path(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = json.loads(request.content)
        method = body["method"]
        if method == "initialize":
            return httpx.Response(200, json=_rpc({}), headers={"mcp-session-id": "sess-1"})
        if method == "tools/list":
            return httpx.Response(
                200,
                json=_rpc(
                    {
                        "tools": [
                            "junk",
                            {"name": "  "},
                            {"name": "zeta", "description": " Z tool ", "inputSchema": {"a": 1}},
                            {"name": "alpha", "inputSchema": "bad"},
                        ]
                    }
                ),
            )
        if method == "resources/list":
            return httpx.Response(
                200,
                json=_rpc(
                    {
                        "resources": [
                            "junk",
                            {"uri": " acme://a "},
                            {"uri": "acme://a"},
                            {"uri": 5},
                        ]
                    }
                ),
            )
        assert method == "tools/call"
        return httpx.Response(
            200,
            json=_rpc(
                {
                    "structuredContent": {"k": "v"},
                    "content": [
                        "junk",
                        {"type": " text ", "text": "hello", "mimeType": "text/plain"},
                        {"unknown": 1},
                    ],
                }
            ),
        )

    _patch_transport(monkeypatch, handler)
    client = ExternalMCPHTTPClient(server=_server())

    snapshot = await client.discover()
    assert [t.name for t in snapshot.tools] == ["alpha", "zeta"]
    assert snapshot.tools[0].description == "External MCP tool."
    assert snapshot.tools[0].input_schema == {}
    assert snapshot.tools[1].description == "Z tool"
    assert snapshot.resources == ("acme://a",)
    assert snapshot.warning is None

    result = await client.call_tool(
        tool_name="ping", arguments={"q": 1}, context_headers={"x-org": "o1"}
    )
    assert result["structured_payload"] == {"k": "v"}
    assert result["content_items"] == [
        {"type": "text", "has_text": True, "text_char_count": 5, "mime_type": "text/plain"}
    ]
    assert result["external_server_id"] == "acme"
    last = seen[-1]
    assert last.headers["mcp-session-id"] == "sess-1"
    assert last.headers["x-org"] == "o1"
    # initialize happened once only.
    assert sum(1 for r in seen if json.loads(r.content)["method"] == "initialize") == 1


@pytest.mark.parametrize(
    "resource_response",
    [
        {"error": {"code": 1, "message": "nope"}},
        {"result": []},
    ],
)
async def test_discover_resources_failure_becomes_warning(
    monkeypatch: pytest.MonkeyPatch, resource_response: dict[str, Any]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        method = json.loads(request.content)["method"]
        if method == "tools/list":
            return httpx.Response(200, json=_rpc({"tools": [{"name": "ping"}]}))
        if method == "resources/list":
            return httpx.Response(200, json=resource_response)
        return httpx.Response(200, json=_rpc({}))

    _patch_transport(monkeypatch, handler)
    snapshot = await ExternalMCPHTTPClient(server=_server()).discover()
    assert snapshot.resources == ()
    assert snapshot.warning is not None


async def test_rpc_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    client = ExternalMCPHTTPClient(server=_server())
    client._initialized = True

    def respond(response: httpx.Response) -> None:
        _patch_transport(monkeypatch, lambda request: response)

    respond(httpx.Response(503, json={}))
    with pytest.raises(ExternalMCPClientError, match="HTTP 503"):
        await client.call_tool(tool_name="ping", arguments={})

    respond(httpx.Response(200, content=b"not json"))
    with pytest.raises(ExternalMCPProtocolError, match="non-JSON"):
        await client.call_tool(tool_name="ping", arguments={})

    respond(httpx.Response(200, json=[1]))
    with pytest.raises(ExternalMCPProtocolError, match="invalid JSON-RPC"):
        await client.call_tool(tool_name="ping", arguments={})

    respond(httpx.Response(200, json={"error": {"code": 7, "message": "boom"}}))
    with pytest.raises(ExternalMCPRemoteError, match=r"boom \(server=acme, code=7\)"):
        await client.call_tool(tool_name="ping", arguments={})

    respond(httpx.Response(200, json={"error": {"code": 7, "message": "  "}}))
    with pytest.raises(ExternalMCPRemoteError, match="returned an RPC error"):
        await client.call_tool(tool_name="ping", arguments={})

    respond(httpx.Response(200, json={"error": "str"}))
    with pytest.raises(ExternalMCPRemoteError, match="'acme' returned an RPC error"):
        await client.call_tool(tool_name="ping", arguments={})

    respond(httpx.Response(200, json={"jsonrpc": "2.0"}))
    with pytest.raises(ExternalMCPProtocolError, match="without result"):
        await client.call_tool(tool_name="ping", arguments={})


async def test_rpc_transport_failure_is_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    _patch_transport(monkeypatch, handler)
    with pytest.raises(ExternalMCPClientError, match="Unable to reach"):
        await ExternalMCPHTTPClient(server=_server()).call_tool(tool_name="ping", arguments={})


def test_parse_tools_and_resources_validation() -> None:
    client = ExternalMCPHTTPClient(server=_server())
    with pytest.raises(ExternalMCPProtocolError, match="result is invalid"):
        client._parse_tools_result([])
    with pytest.raises(ExternalMCPProtocolError, match="missing tools"):
        client._parse_tools_result({"tools": "x"})
    with pytest.raises(ExternalMCPProtocolError, match="no usable tools"):
        client._parse_tools_result({"tools": [1, {"name": ""}]})
    with pytest.raises(ExternalMCPProtocolError, match="result is invalid"):
        client._parse_resources_result("x")
    with pytest.raises(ExternalMCPProtocolError, match="missing resources"):
        client._parse_resources_result({})


def test_compact_tool_result_validation() -> None:
    client = ExternalMCPHTTPClient(server=_server())
    with pytest.raises(ExternalMCPProtocolError, match="acme:ping"):
        client._compact_tool_result(tool_name="ping", result="x")
    with pytest.raises(ExternalMCPRemoteError, match="reported an error"):
        client._compact_tool_result(tool_name="ping", result={"isError": True})
    compact = client._compact_tool_result(tool_name="ping", result={"content": "nope"})
    assert "content_items" not in compact
    assert compact["result_keys"] == ["content"]


async def test_concurrent_calls_initialize_once(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    methods: list[str] = []

    class _SlowTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            method = json.loads(request.content)["method"]
            methods.append(method)
            await asyncio.sleep(0.01)
            return httpx.Response(200, json=_rpc({}))

    real = _REAL_CLIENT
    monkeypatch.setattr(
        module.httpx, "AsyncClient", lambda **kw: real(transport=_SlowTransport(), **kw)
    )
    client = ExternalMCPHTTPClient(server=_server())
    await asyncio.gather(
        client.call_tool(tool_name="ping", arguments={}),
        client.call_tool(tool_name="ping", arguments={}),
    )
    assert methods.count("initialize") == 1
    assert methods.count("tools/call") == 2
