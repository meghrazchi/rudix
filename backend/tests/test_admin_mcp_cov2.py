# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from types import SimpleNamespace
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/mcp"


@pytest.mark.asyncio
async def test_policy_patch_updates_rate_limit_switch(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    resp = await cov_client.patch(
        f"{BASE}/policy", headers=headers, json={"rate_limit_enabled": False}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["rate_limit_enabled"] is False
    assert resp.json()["organization_id"] == str(org.id)
    again = await cov_client.get(f"{BASE}/policy", headers=headers)
    assert again.json()["rate_limit_enabled"] is False


@pytest.mark.asyncio
async def test_status_reports_a_missing_sdk_dependency(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.mcp.dependencies as mcp_dependencies

    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)

    def missing() -> Any:
        raise ImportError("fastmcp is not installed")

    monkeypatch.setattr(mcp_dependencies, "load_fastmcp_class", missing)
    resp = await cov_client.get(f"{BASE}/status", headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["failed_dependencies"]
    assert "fastmcp is not installed" not in resp.text


@pytest.mark.asyncio
async def test_tool_listing_when_enabled_lists_bindings_and_survives_runtime_failure(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.mcp.server as mcp_server

    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    monkeypatch.setattr(settings, "feature_enable_mcp", True)

    binding = SimpleNamespace(
        internal_name="documents.search",
        public_name="search_documents",
        public_spec=SimpleNamespace(description="Search documents", capability="read"),
        deprecated_alias=False,
    )
    monkeypatch.setattr(
        mcp_server, "_build_mcp_tool_runtime", lambda: SimpleNamespace(bindings={"a": binding})
    )
    listed = await cov_client.get(f"{BASE}/tools", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["public_name"] == "search_documents"
    assert listed.json()["items"][0]["name"] == "documents.search"

    def broken() -> Any:
        raise RuntimeError("runtime unavailable")

    monkeypatch.setattr(mcp_server, "_build_mcp_tool_runtime", broken)
    degraded = await cov_client.get(f"{BASE}/tools", headers=headers)
    assert degraded.status_code == 200
    assert degraded.json() == {"items": [], "total": 0}
