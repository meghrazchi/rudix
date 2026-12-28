"""Manager behaviours: idempotent registration, name collisions, MCP surface, failures."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

from app.application.ai_security import gate
from app.auth.models import AuthenticatedPrincipal
from app.core.config import MCPExternalServerSettings
from app.domains.agents.schemas import ToolCall, ToolSurface
from app.domains.agents.services import AgentToolExecutor, ToolRegistry, build_default_tool_specs
from app.domains.agents.services.external_mcp import (
    ExternalMCPDiscoveredTool,
    ExternalMCPDiscoverySnapshot,
    ExternalMCPToolManager,
)
from app.domains.agents.services.external_mcp.http_client import ExternalMCPHTTPClient
from app.domains.agents.services.external_mcp.types import ExternalMCPClientError


@pytest.fixture(autouse=True)
def _outbound_guard_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """No database here. A flag that cannot be read stops calls to an external server
    (R19-07), so say that this organization has the guard switched off."""
    monkeypatch.setattr(gate.inline_guard, "remembered", lambda _: False)


def _server(**overrides: Any) -> MCPExternalServerSettings:
    data: dict[str, Any] = {
        "server_id": "acme_tools",
        "base_url": "https://mcp.example.com/mcp",
        "allow_tools": ["lookup", "Lookup!"],
        "read_only_tools": ["lookup"],
    }
    data.update(overrides)
    return MCPExternalServerSettings.model_validate(data)


class _Client:
    def __init__(
        self, *, warning: str | None = None, fail_call: bool = False, delay: float = 0
    ) -> None:
        self.discover_calls = 0
        self.warning = warning
        self.fail_call = fail_call
        self.delay = delay

    async def discover(self) -> ExternalMCPDiscoverySnapshot:
        self.discover_calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        return ExternalMCPDiscoverySnapshot(
            server_id="acme_tools",
            tools=(
                ExternalMCPDiscoveredTool(name="lookup", description="d", input_schema={}),
                ExternalMCPDiscoveredTool(name="Lookup!", description="d", input_schema={}),
            ),
            resources=("acme://r",),
            warning=self.warning,
        )

    async def call_tool(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        context_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if self.fail_call:
            raise ExternalMCPClientError("upstream said secret-token-123")
        return {"external_tool_name": tool_name}


def test_default_client_factory_builds_http_client_and_summary_property() -> None:
    server = _server()
    manager = ExternalMCPToolManager(external_servers=(server,), feature_enabled=True)
    client = manager._client_factory(server)
    assert isinstance(client, ExternalMCPHTTPClient)
    assert manager.enabled is True
    assert manager.summary.configured_servers == 1
    assert manager.summary.discovered_servers == 0

    disabled = ExternalMCPToolManager(
        external_servers=(_server(enabled=False),), feature_enabled=True
    )
    assert disabled.enabled is False and disabled.summary.configured_servers == 0


async def test_disabled_manager_registers_nothing() -> None:
    manager = ExternalMCPToolManager(
        external_servers=(_server(),), feature_enabled=False, client_factory=lambda s: _Client()
    )
    registry = ToolRegistry(specs=build_default_tool_specs())
    summary = await manager.ensure_registered(registry=registry)
    assert summary.registered_tools == () and summary.enabled is False


async def test_registration_is_idempotent_and_collisions_get_suffixes() -> None:
    client = _Client(warning="resources/list not supported")
    manager = ExternalMCPToolManager(
        external_servers=(_server(expose_on_mcp_surface=True),),
        feature_enabled=True,
        client_factory=lambda s: client,
    )
    registry = ToolRegistry(specs=build_default_tool_specs())
    first = await manager.ensure_registered(registry=registry)
    second = await manager.ensure_registered(registry=registry)

    assert second is first and client.discover_calls == 1
    # "lookup" and "Lookup!" both slug to "lookup": the second one gets a numeric suffix.
    assert first.registered_tools == (
        "external_mcp.acme_tools.lookup",
        "external_mcp.acme_tools.lookup_2",
    )
    assert first.warnings == (
        "external server 'acme_tools' resources warning: resources/list not supported",
    )
    assert first.discovered_resources == {"acme_tools": ("acme://r",)}

    spec = registry.get_spec("external_mcp.acme_tools.lookup")
    assert spec is not None
    assert ToolSurface.mcp in spec.surfaces and ToolSurface.api in spec.surfaces
    api_only = _server(server_id="other_srv")
    other = ExternalMCPToolManager(
        external_servers=(api_only,), feature_enabled=True, client_factory=lambda s: _Client()
    )
    await other.ensure_registered(registry=registry)
    other_spec = registry.get_spec("external_mcp.other_srv.lookup")
    assert other_spec is not None and ToolSurface.mcp not in other_spec.surfaces


async def test_concurrent_registration_discovers_once() -> None:
    client = _Client(delay=0.02)
    manager = ExternalMCPToolManager(
        external_servers=(_server(),), feature_enabled=True, client_factory=lambda s: client
    )
    registry = ToolRegistry(specs=build_default_tool_specs())
    results = await asyncio.gather(
        manager.ensure_registered(registry=registry),
        manager.ensure_registered(registry=registry),
    )
    assert client.discover_calls == 1
    assert results[0] is results[1]
    assert len(results[0].registered_tools) == 2


async def test_failed_tool_call_returns_a_safe_error() -> None:
    manager = ExternalMCPToolManager(
        external_servers=(_server(),),
        feature_enabled=True,
        client_factory=lambda s: _Client(fail_call=True),
    )
    registry = ToolRegistry(specs=build_default_tool_specs())
    await manager.ensure_registered(registry=registry)

    org = str(uuid4())
    call = ToolCall(
        run_id=str(uuid4()),
        tool_name="external_mcp.acme_tools.lookup",
        organization_id=org,
        user_id=str(uuid4()),
        surface=ToolSurface.api,
        arguments={"q": "x"},
    )
    principal = AuthenticatedPrincipal(
        user_id=call.user_id,
        organization_id=org,
        email="owner@example.com",
        roles=["owner"],
        auth_provider="app",
    )
    result = await AgentToolExecutor(registry=registry).execute(
        session=None, call=call, principal=principal, request_id=None
    )
    assert result.success is False
    assert result.error is not None
    assert result.error.safe_message == "Tool call validation failed."
    assert "secret-token-123" not in str(result.error.model_dump())
    assert result.error.details == {
        "error": "External MCP tool call failed for server 'acme_tools'."
    }


def test_servers_default_to_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "mcp_external_servers", [_server(), _server(enabled=False)])
    manager = ExternalMCPToolManager(feature_enabled=True)
    assert manager.summary.configured_servers == 1
