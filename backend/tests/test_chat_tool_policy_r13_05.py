"""Chat tool orchestration (F342) under the organization's tool policy, with execution
records taken from what the pipeline ran (R13-05)."""

# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas.agent_policy import OrgToolPolicyOverride, ToolPolicyUpsertRequest
from app.domains.agents.services.policy_service import AgentPolicyService
from app.domains.chat.services.tool_orchestrator import (
    ChatExecutionFacts,
    ChatToolOrchestrator,
    record_executions,
)
from app.models.agent_policy import AgentToolPolicyOverride
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

URL = "/api/v1/admin/chat-tools/availability"
FEATURES = {"feature_enable_connectors": True, "feature_enable_graph_rag": True}


def _principal(role: str = "member") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id="user-1", organization_id="org-1", roles=[role], auth_provider="app"
    )


def _orchestrate(
    overrides: dict[str, OrgToolPolicyOverride] | None = None, role: str = "member"
) -> dict[str, object]:
    result = ChatToolOrchestrator().orchestrate(
        planner_strategy="standard",
        principal=_principal(role),
        feature_availability=FEATURES,
        disabled_tool_names=frozenset(),
        source_scope_mode="collection",
        overrides=overrides,
    )
    return {record.tool_name: record for record in result.tool_calls}


def test_overrides_deny_disable_require_approval_and_replace_roles() -> None:
    records = _orchestrate(
        {
            "document_search": OrgToolPolicyOverride(tool_name="document_search", enabled=False),
            "graph_search": OrgToolPolicyOverride(tool_name="graph_search", approval_required=True),
            "citation_preview": OrgToolPolicyOverride(
                tool_name="citation_preview", required_roles=["owner"]
            ),
            "collection_search": OrgToolPolicyOverride(
                tool_name="collection_search", approval_required=False
            ),
        }
    )
    assert records["document_search"].denial_reason == "org_policy_disabled"  # type: ignore[attr-defined]
    assert records["graph_search"].denial_reason == "approval_required"  # type: ignore[attr-defined]
    assert records["citation_preview"].denial_reason == "insufficient_role"  # type: ignore[attr-defined]
    assert records["collection_search"].authorized is True  # type: ignore[attr-defined]
    # A role override can also open a capability to a role it did not list.
    elevated = _orchestrate(
        {
            "evaluation_lookup": OrgToolPolicyOverride(
                tool_name="evaluation_lookup", required_roles=["member"]
            )
        }
    )
    assert elevated["evaluation_lookup"].denial_reason != "insufficient_role"  # type: ignore[attr-defined]


def test_authorized_tools_are_not_executed_until_the_pipeline_ran_them() -> None:
    result = ChatToolOrchestrator().orchestrate(
        planner_strategy="standard",
        principal=_principal(),
        feature_availability=FEATURES,
        disabled_tool_names=frozenset(),
        source_scope_mode="collection",
    )
    assert result.authorized_count > 0
    assert result.executed_count == 0 and result.succeeded_count == 0
    assert record_executions(None, ChatExecutionFacts()) is None
    recorded = record_executions(
        result,
        ChatExecutionFacts(
            retrieval_ran=True,
            collection_scoped=True,
            graph_attempted=True,
            graph_failed=True,
            citation_count=2,
        ),
    )
    assert recorded is result
    calls = {record.tool_name: record for record in result.tool_calls}
    assert (calls["document_search"].executed, calls["document_search"].succeeded) == (True, True)
    assert calls["collection_search"].executed is True
    assert (calls["graph_search"].executed, calls["graph_search"].succeeded) == (True, False)
    assert calls["citation_preview"].executed is True
    assert calls["connector_search"].executed is False
    assert calls["feedback_creation"].executed is False
    nothing_ran = record_executions(result, ChatExecutionFacts())
    assert nothing_ran is not None and nothing_ran.executed_count == 0


def test_a_denied_tool_keeps_its_denial_after_recording() -> None:
    disabled = OrgToolPolicyOverride(tool_name="document_search", enabled=False)
    result = ChatToolOrchestrator().orchestrate(
        planner_strategy="standard",
        principal=_principal(),
        feature_availability=FEATURES,
        disabled_tool_names=frozenset(),
        overrides={"document_search": disabled},
    )
    record_executions(result, ChatExecutionFacts(retrieval_ran=True))
    search = next(r for r in result.tool_calls if r.tool_name == "document_search")
    # Orchestration is advisory: retrieval ran anyway, so the record says so and keeps the
    # denial reason instead of claiming the capability did not run.
    assert search.authorized is False and search.fallback_used
    assert search.executed is True and search.succeeded is True
    assert search.denial_reason == "org_policy_disabled"


@pytest.mark.asyncio
async def test_the_agent_policy_api_accepts_chat_capabilities(db_session: AsyncSession) -> None:
    org = uuid4()
    response = await AgentPolicyService().upsert_tool_override(
        db_session,
        organization_id=org,
        tool_name="graph_search",
        updated_by_user_id=uuid4(),
        request=ToolPolicyUpsertRequest(enabled=True, approval_required=True),
    )
    assert response.override.tool_name == "graph_search"
    with pytest.raises(ValueError, match="Unknown tool"):
        await AgentPolicyService().upsert_tool_override(
            db_session,
            organization_id=org,
            tool_name="not_a_tool",
            updated_by_user_id=uuid4(),
            request=ToolPolicyUpsertRequest(),
        )


@pytest.mark.isolation
@pytest.mark.asyncio
async def test_availability_shows_effective_roles_and_approval_of_this_org_only(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_graph_rag", True)
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, other_org, _ = await seed_principal(db_session, OrganizationRole.admin)
    db_session.add_all(
        [
            AgentToolPolicyOverride(
                organization_id=org.id,
                tool_name="citation_preview",
                enabled=True,
                approval_required=True,
                required_roles_json=["owner", "admin"],
            ),
            AgentToolPolicyOverride(
                organization_id=org.id,
                tool_name="feedback_creation",
                enabled=True,
                approval_required=False,
            ),
            AgentToolPolicyOverride(
                organization_id=other_org.id,
                tool_name="document_search",
                enabled=True,
                approval_required=True,
            ),
        ]
    )
    await db_session.commit()

    tools = {t["name"]: t for t in (await cov_client.get(URL, headers=headers)).json()["tools"]}
    preview = tools["citation_preview"]
    assert preview["approval_required"] is True
    assert preview["required_roles"] == ["admin", "owner"]
    assert preview["org_policy_enabled"] is True and preview["available"] is False
    assert tools["feedback_creation"]["available"] is True
    assert tools["document_search"]["approval_required"] is False
    assert tools["document_search"]["available"] is True
