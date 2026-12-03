"""Organization overrides only tighten side-effect tools, inline runs never offer approval
tools, and an MCP call goes through the organization's overrides (R13-05)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.schemas import (
    AgentRuntimeMode,
    AgentRuntimeRequest,
    ToolBudget,
    ToolCall,
    ToolEffectPolicy,
    ToolErrorCode,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.schemas.agent_policy import (
    OrgToolPolicyOverride,
    ToolPolicyUpsertRequest,
)
from app.domains.agents.services import (
    AgentToolExecutor,
    ToolRegistry,
    build_default_tool_specs,
)
from app.domains.agents.services import tool_loop_setup as loop_setup
from app.domains.agents.services.policy_service import AgentPolicyService
from app.domains.agents.services.tool_policy_overrides import (
    ToolPolicyResolver,
    apply_tool_override,
    effective_approval,
    effective_roles,
    loosening_reason,
)
from app.domains.agents.services.tool_selector import (
    LOOP_TOOL_NAMES,
    ToolSelectionInput,
    select_tools,
)
from app.mcp.server import MCPToolRuntime
from app.models import Organization

ORG = uuid4()
USER = uuid4()


def _side_effect(**values: Any) -> ToolSpec:
    fields: dict[str, Any] = {
        "name": "documents.reindex",
        "description": "Reindex one document for policy tightening tests.",
        "capability": "documents.write",
        "effect_policy": ToolEffectPolicy.side_effect,
        "required_roles": ["owner", "admin"],
        "surfaces": [ToolSurface.api],
        "approval_required": True,
        "budget": ToolBudget(max_calls_per_run=5, timeout_ms=500),
    }
    fields.update(values)
    return ToolSpec(**fields)


def _read_only() -> ToolSpec:
    return _side_effect(
        name="documents.get", effect_policy=ToolEffectPolicy.read_only, approval_required=False
    )


# --- pure rules ---------------------------------------------------------------------------


def test_side_effect_roles_are_only_narrowed() -> None:
    spec = _side_effect()
    assert effective_roles(spec, None) == ["owner", "admin"]
    assert effective_roles(spec, ["owner"]) == ["owner"]
    # Roles outside the tool's own are dropped; none left keeps the tool's roles.
    assert effective_roles(spec, ["viewer", "admin"]) == ["admin"]
    assert effective_roles(spec, ["viewer"]) == ["owner", "admin"]
    # A read-only tool takes the override as it is.
    assert effective_roles(_read_only(), ["viewer"]) == ["viewer"]


def test_side_effect_approval_cannot_be_removed() -> None:
    spec = _side_effect()
    assert effective_approval(spec, None) is True
    assert effective_approval(spec, False) is True
    no_approval = _side_effect(approval_required=False)
    assert effective_approval(no_approval, True) is True
    assert effective_approval(no_approval, False) is False
    assert effective_approval(_read_only(), True) is True
    read_only_with_approval = _read_only().model_copy(update={"approval_required": True})
    assert effective_approval(read_only_with_approval, False) is False


def test_loosening_reason_names_what_an_override_would_weaken() -> None:
    spec = _side_effect()
    assert (
        loosening_reason(_read_only(), approval_required=False, required_roles=["viewer"]) is None
    )
    assert loosening_reason(spec, approval_required=None, required_roles=None) is None
    assert loosening_reason(spec, approval_required=True, required_roles=["owner"]) is None
    assert "approval" in str(loosening_reason(spec, approval_required=False, required_roles=None))
    reason = loosening_reason(spec, approval_required=None, required_roles=["viewer", "admin"])
    assert reason is not None and "viewer" in reason
    no_approval = _side_effect(approval_required=False)
    assert loosening_reason(no_approval, approval_required=False, required_roles=None) is None


def test_apply_tool_override_keeps_the_side_effect_baseline() -> None:
    effective = apply_tool_override(
        _side_effect(),
        OrgToolPolicyOverride(
            tool_name="documents.reindex", approval_required=False, required_roles=["viewer"]
        ),
    )
    assert effective.approval_required is True
    assert effective.required_roles == ["owner", "admin"]


# --- the admin write path -----------------------------------------------------------------


class _Repo:
    def __init__(self) -> None:
        self.upserts: list[dict[str, Any]] = []

    async def upsert(self, session: Any, **kwargs: Any) -> Any:
        self.upserts.append(kwargs)
        return SimpleNamespace(
            tool_name=kwargs["tool_name"],
            enabled=kwargs["enabled"],
            approval_required=kwargs["approval_required"],
            required_roles_json=kwargs["required_roles"],
            max_calls_per_run=None,
            max_input_bytes=None,
            max_output_bytes=None,
            timeout_ms=None,
            max_retry_attempts=None,
            updated_at=None,
            updated_by_user_id=None,
        )


def _service() -> tuple[AgentPolicyService, _Repo]:
    repo = _Repo()
    service = AgentPolicyService(
        tool_policy_repository=repo,  # type: ignore[arg-type]
        governance_repository=object(),  # type: ignore[arg-type]
    )
    return service, repo


async def _upsert(service: AgentPolicyService, tool_name: str, **fields: Any) -> Any:
    return await service.upsert_tool_override(
        object(),  # type: ignore[arg-type]
        organization_id=ORG,
        tool_name=tool_name,
        updated_by_user_id=USER,
        request=ToolPolicyUpsertRequest(**fields),
    )


@pytest.mark.asyncio
async def test_upsert_rejects_loosening_a_side_effect_tool() -> None:
    service, repo = _service()
    with pytest.raises(ValueError, match="approval cannot be turned off"):
        await _upsert(service, "documents.reindex", approval_required=False)
    with pytest.raises(ValueError, match="roles may not be widened"):
        await _upsert(service, "documents.delete", required_roles=["viewer"])
    assert repo.upserts == []
    tightened = await _upsert(
        service, "documents.reindex", approval_required=True, required_roles=["owner"]
    )
    assert tightened.enforcement == "enforced"
    assert tightened.override.required_roles == ["owner"]


@pytest.mark.asyncio
async def test_chat_capability_overrides_are_reported_as_advisory() -> None:
    service, _ = _service()
    response = await _upsert(service, "document_search", enabled=False)
    assert response.enforcement == "advisory"
    read_only = await _upsert(service, "search_documents", required_roles=["owner"])
    assert read_only.enforcement == "enforced"


def test_the_effective_policy_view_shows_the_tightened_side_effect_policy() -> None:
    service, _ = _service()
    spec = service._spec_by_name["documents.reindex"]
    state = service._resolve_tool_state(
        spec,
        SimpleNamespace(  # type: ignore[arg-type]
            enabled=True,
            approval_required=False,
            required_roles_json=["viewer"],
            max_calls_per_run=None,
            max_input_bytes=None,
            max_output_bytes=None,
            timeout_ms=None,
            max_retry_attempts=None,
        ),
    )
    assert state.approval_required is True
    assert state.required_roles == list(spec.required_roles)


# --- inline runs never offer approval tools -----------------------------------------------


def _handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    del call, principal
    return {}


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    for spec in build_default_tool_specs():
        if spec.name in LOOP_TOOL_NAMES:
            registry.register_tool(spec=spec, handler=_handler)
    return registry


def test_selection_drops_approval_tools_when_runs_cannot_resume() -> None:
    def _select(**kwargs: Any) -> Any:
        return select_tools(
            _registry(),
            ToolSelectionInput(
                question="What is the notice period?",
                mode=AgentRuntimeMode.auto,
                scoped_document_count=0,
                roles=frozenset({"viewer"}),
                spec_max_tokens=1000,
                approval_overrides={"search_documents": True},
                **kwargs,
            ),
        )

    inline = _select(approval_resumable=False)
    assert inline.excluded["search_documents"] == "approval_inline"
    assert "search_documents" not in inline.tool_names
    worker = _select()
    assert "search_documents" in worker.tool_names


@pytest.mark.asyncio
async def test_run_selection_reads_approval_overrides_and_the_execution_mode(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = Organization(name="Inline Approval Org", slug="inline-approval-org")
    db_session.add(org)
    await db_session.flush()
    await AgentToolPolicyRepository().upsert(
        db_session,
        organization_id=org.id,
        tool_name="search_documents",
        updated_by_user_id=None,
        enabled=True,
        approval_required=True,
        required_roles=None,
        max_calls_per_run=None,
        max_input_bytes=None,
        max_output_bytes=None,
        timeout_ms=None,
        max_retry_attempts=None,
    )
    rt: Any = SimpleNamespace(_registry=_registry())
    principal = AuthenticatedPrincipal(
        user_id=str(uuid4()),
        organization_id=str(org.id),
        email=None,
        roles=["viewer"],
        auth_provider="app",
    )

    async def _select() -> Any:
        return await loop_setup.select_run_tools(
            rt,
            session=db_session,
            organization_id=org.id,
            principal=principal,
            request=AgentRuntimeRequest(objective="What is the notice period?"),
            scoped_document_count=0,
        )

    monkeypatch.setattr(settings, "agent_run_execution", "inline")
    assert (await _select()).excluded["search_documents"] == "approval_inline"
    monkeypatch.setattr(settings, "agent_run_execution", "worker")
    assert "search_documents" in (await _select()).tool_names


# --- MCP goes through the organization's overrides ----------------------------------------


@pytest.mark.asyncio
async def test_an_mcp_call_to_a_tool_the_organization_disabled_is_refused(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = Organization(name="MCP Override Org", slug="mcp-override-org")
    other = Organization(name="MCP Other Org", slug="mcp-other-org")
    db_session.add_all([org, other])
    await db_session.flush()
    await AgentToolPolicyRepository().upsert(
        db_session,
        organization_id=org.id,
        tool_name="search_documents",
        updated_by_user_id=None,
        enabled=False,
        approval_required=None,
        required_roles=None,
        max_calls_per_run=None,
        max_input_bytes=None,
        max_output_bytes=None,
        timeout_ms=None,
        max_retry_attempts=None,
    )

    @asynccontextmanager
    async def _factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    handled: list[ToolCall] = []

    async def _handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        handled.append(call)
        return {"items": [], "total": 0}

    runtime = MCPToolRuntime()
    spec = runtime.registry.get_spec("search_documents")
    assert spec is not None
    registry = ToolRegistry()
    registry.register_tool(spec=spec, handler=_handler)
    # The real executor and resolver, reading overrides through the test database.
    runtime._executor = AgentToolExecutor(
        registry=registry, policy_resolver=ToolPolicyResolver(session_factory=_factory)
    )

    acting: dict[str, UUID] = {"org": org.id}

    async def _principal(_: dict[str, str]) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(
            user_id=str(uuid4()),
            organization_id=str(acting["org"]),
            email=None,
            roles=["viewer"],
            auth_provider="app",
        )

    async def _no_policy(_: str | None) -> None:
        return None

    async def _no_limit(**_: Any) -> None:
        return None

    monkeypatch.setattr(settings, "feature_enable_mcp", True)
    monkeypatch.setattr("app.mcp.server.get_http_headers_from_context", lambda: {})
    monkeypatch.setattr("app.mcp.server.resolve_mcp_principal", _principal)
    monkeypatch.setattr("app.mcp.server.load_org_mcp_policy", _no_policy)
    monkeypatch.setattr("app.mcp.server.enforce_mcp_rate_limit", _no_limit)

    refused = await runtime.execute_tool(
        tool_name="search_documents", arguments={"query": "notice period"}
    )
    assert refused["success"] is False
    assert refused["error"]["code"] == ToolErrorCode.tool_unavailable.value
    assert handled == []

    # Another organization's override never applies.
    acting["org"] = other.id
    allowed = await runtime.execute_tool(
        tool_name="search_documents", arguments={"query": "notice period"}
    )
    assert allowed["success"] is True
    assert len(handled) == 1
