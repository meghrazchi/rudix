# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.chat.services.tool_orchestrator import CHAT_TOOL_CAPABILITIES
from app.models.agent_policy import AgentToolPolicyOverride
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

URL = "/api/v1/admin/chat-tools/availability"


@pytest.mark.asyncio
async def test_availability_combines_feature_flags_and_org_policy(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_connectors", False)
    monkeypatch.setattr(settings, "feature_enable_graph_rag", True)
    monkeypatch.setattr(settings, "feature_enable_chat_tool_orchestration", True)
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    db_session.add(
        AgentToolPolicyOverride(organization_id=org.id, tool_name="document_search", enabled=False)
    )
    await db_session.commit()

    r = await cov_client.get(URL, headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["organization_id"] == str(org.id)
    assert body["feature_enabled"] is True
    tools = {t["name"]: t for t in body["tools"]}
    assert set(tools) == {cap.name for cap in CHAT_TOOL_CAPABILITIES}

    search = tools["document_search"]
    assert search["feature_available"] is True
    assert search["org_policy_enabled"] is False
    assert search["available"] is False

    connector_tools = [
        t for t in tools.values() if t["feature_flag"] == "feature_enable_connectors"
    ]
    assert connector_tools
    for t in connector_tools:
        assert t["feature_available"] is False and t["available"] is False
        assert t["org_policy_enabled"] is True
    graph_tools = [t for t in tools.values() if t["feature_flag"] == "feature_enable_graph_rag"]
    assert graph_tools and all(t["available"] for t in graph_tools)
    for t in tools.values():
        assert t["required_roles"] == sorted(t["required_roles"])


@pytest.mark.asyncio
async def test_availability_ignores_other_org_policies_and_requires_admin(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    _, other_org, _ = await seed_principal(db_session, OrganizationRole.admin)
    db_session.add(
        AgentToolPolicyOverride(
            organization_id=other_org.id, tool_name="document_search", enabled=False
        )
    )
    await db_session.commit()

    r = await cov_client.get(URL, headers=headers)
    tools = {t["name"]: t for t in r.json()["tools"]}
    assert tools["document_search"]["org_policy_enabled"] is True

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    assert (await cov_client.get(URL, headers=member_headers)).status_code == 403
    assert (await cov_client.get(URL)).status_code == 401
