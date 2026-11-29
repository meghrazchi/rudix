"""GET /admin/chat-tools/availability reports organisation-resolved flags (0.9.0, R09-08).

``chat_tool_orchestration`` joined the override registry in 0.9.0 and the chat pipeline reads
it, and ``graph_rag``, per organisation; the admin availability view must show the same
values instead of the environment defaults.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_quotas_f154 import (  # noqa: F401  (pytest fixtures re-exported)
    _auth,
    admin_ctx,
    quota_client,
)

from app.core.config import settings
from app.domains.admin.services.feature_flag_service import FeatureFlagService

pytestmark = pytest.mark.asyncio

URL = "/api/v1/admin/chat-tools/availability"


def _graph_tools(body: dict) -> list[dict]:
    return [tool for tool in body["tools"] if tool["feature_flag"] == "feature_enable_graph_rag"]


async def test_without_overrides_the_environment_decides(
    quota_client: AsyncClient,  # noqa: F811
    admin_ctx: dict,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_chat_tool_orchestration", False)
    monkeypatch.setattr(settings, "feature_enable_graph_rag", False)

    response = await quota_client.get(URL, headers=_auth(admin_ctx["token"]))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["feature_enabled"] is False
    assert all(tool["feature_available"] is False for tool in _graph_tools(body))


@pytest.mark.parametrize("override", [True, False])
async def test_organisation_overrides_replace_the_environment_default(
    override: bool,
    quota_client: AsyncClient,  # noqa: F811
    admin_ctx: dict,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_chat_tool_orchestration", not override)
    monkeypatch.setattr(settings, "feature_enable_graph_rag", not override)
    service = FeatureFlagService()
    for name in ("chat_tool_orchestration", "graph_rag"):
        await service.set_flag(
            db_session,
            organization_id=UUID(admin_ctx["org_id"]),
            flag_name=name,
            enabled=override,
            reason="R09-08 test",
            overridden_by_user_id=None,
        )
    await db_session.commit()

    response = await quota_client.get(URL, headers=_auth(admin_ctx["token"]))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["feature_enabled"] is override
    graph_tools = _graph_tools(body)
    assert graph_tools
    assert all(tool["feature_available"] is override for tool in graph_tools)
