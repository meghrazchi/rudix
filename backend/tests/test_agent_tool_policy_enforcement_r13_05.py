"""Organization tool policy overrides applied by the tool executor (F173, R13-05)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.db.tenant_context import get_current_tenant_id
from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.schemas import (
    AgentRuntimeMode,
    ToolBudget,
    ToolCall,
    ToolEffectPolicy,
    ToolErrorCode,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.schemas.agent_policy import OrgToolPolicyOverride
from app.domains.agents.services import AgentToolExecutor, ToolRegistry
from app.domains.agents.services.tool_policy_overrides import (
    ToolDisabledError,
    ToolPolicyResolver,
    apply_tool_override,
)
from app.domains.agents.services.tool_selector import ToolSelectionInput, select_tools
from app.models import AuditLog, Organization, User
from app.models.enums import AgentApprovalStatus, AgentRunStatus


def _spec(name: str = "documents.get", **values: Any) -> ToolSpec:
    fields: dict[str, Any] = {
        "name": name,
        "description": "Read one document for policy enforcement tests.",
        "capability": "documents.read",
        "effect_policy": ToolEffectPolicy.read_only,
        "required_roles": ["viewer", "admin"],
        "surfaces": [ToolSurface.api],
        "budget": ToolBudget(max_calls_per_run=5, timeout_ms=500),
    }
    fields.update(values)
    return ToolSpec(**fields)


def _principal(user_id: UUID, organization_id: UUID, role: str = "viewer") -> Any:
    return AuthenticatedPrincipal(
        user_id=str(user_id),
        organization_id=str(organization_id),
        email="policy@example.com",
        roles=[role],
        auth_provider="app",
    )


# --- pure rules ---------------------------------------------------------------------------


def test_apply_tool_override_replaces_roles_approval_and_budget() -> None:
    spec = _spec()
    assert apply_tool_override(spec, None) is spec
    effective = apply_tool_override(
        spec,
        OrgToolPolicyOverride(
            tool_name=spec.name,
            approval_required=True,
            required_roles=["admin"],
            max_calls_per_run=1,
            max_input_bytes=1024,
            max_output_bytes=2048,
            timeout_ms=200,
            max_retry_attempts=0,
        ),
    )
    assert effective.required_roles == ["admin"]
    assert effective.approval_required is True
    assert effective.budget == ToolBudget(
        max_calls_per_run=1,
        max_input_bytes=1024,
        max_output_bytes=2048,
        timeout_ms=200,
        max_retry_attempts=0,
    )
    # Fields left unset keep the tool's own values.
    partial = apply_tool_override(spec, OrgToolPolicyOverride(tool_name=spec.name))
    assert partial.required_roles == spec.required_roles
    assert partial.approval_required is spec.approval_required
    assert partial.budget == spec.budget


def test_override_budgets_are_capped_at_the_deployment_ceilings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "agent_tool_max_calls_per_run", 7)
    monkeypatch.setattr(settings, "agent_tool_max_input_bytes", 4096)
    monkeypatch.setattr(settings, "agent_tool_max_output_bytes", 8192)
    monkeypatch.setattr(settings, "agent_tool_timeout_ms", 1000)
    monkeypatch.setattr(settings, "agent_tool_max_retry_attempts", 1)
    effective = apply_tool_override(
        _spec(),
        OrgToolPolicyOverride(
            tool_name="documents.get",
            max_calls_per_run=500,
            max_input_bytes=10_000_000,
            max_output_bytes=10_000_000,
            timeout_ms=300_000,
            max_retry_attempts=10,
        ),
    )
    assert effective.budget == ToolBudget(
        max_calls_per_run=7,
        max_input_bytes=4096,
        max_output_bytes=8192,
        timeout_ms=1000,
        max_retry_attempts=1,
    )


class _Repo:
    def __init__(self, overrides: dict[str, OrgToolPolicyOverride]) -> None:
        self.overrides = overrides
        self.sessions: list[Any] = []

    async def overrides_cached(
        self, session: Any, *, organization_id: UUID
    ) -> dict[str, OrgToolPolicyOverride]:
        self.sessions.append(session)
        return self.overrides


@pytest.mark.asyncio
async def test_resolver_reads_the_session_or_its_own_factory() -> None:
    override = OrgToolPolicyOverride(tool_name="documents.get", enabled=False)
    repo = _Repo({"documents.get": override})
    org = str(uuid4())
    resolver = ToolPolicyResolver(repository=repo)  # type: ignore[arg-type]
    assert await resolver.override_for(None, organization_id="not-a-uuid", tool_name="x") is None
    # No session and no factory: the tool's own specification applies.
    assert await resolver.override_for(None, organization_id=org, tool_name="documents.get") is None
    session = object()
    found = await resolver.override_for(
        session,  # type: ignore[arg-type]
        organization_id=org,
        tool_name="documents.get",
    )
    assert found is override
    with pytest.raises(ToolDisabledError):
        await resolver.effective_spec(
            session,  # type: ignore[arg-type]
            spec=_spec(),
            organization_id=org,
        )

    own = _OwnSession()

    @asynccontextmanager
    async def _factory() -> Any:
        yield own

    with_factory = ToolPolicyResolver(repository=repo, session_factory=_factory)  # type: ignore[arg-type]
    assert (
        await with_factory.override_for(None, organization_id=org, tool_name="documents.get")
        is override
    )
    assert repo.sessions[-1] is own


class _OwnSession:
    """A session-less adapter's own session: records the tenant bound during the lookup."""

    def __init__(self) -> None:
        self.info: dict[str, Any] = {}
        self.context_tenant: UUID | None = None

    def in_transaction(self) -> bool:
        return False


class _TenantRecordingRepo(_Repo):
    async def overrides_cached(
        self, session: Any, *, organization_id: UUID
    ) -> dict[str, OrgToolPolicyOverride]:
        session.context_tenant = get_current_tenant_id()
        return await super().overrides_cached(session, organization_id=organization_id)


@pytest.mark.asyncio
async def test_the_session_less_lookup_binds_the_calling_organization() -> None:
    # Strict RLS returns no rows without a bound tenant, so the MCP lookup must bind it.
    org = uuid4()
    override = OrgToolPolicyOverride(tool_name="documents.get", enabled=False)
    own = _OwnSession()

    @asynccontextmanager
    async def _factory() -> Any:
        yield own

    resolver = ToolPolicyResolver(
        repository=_TenantRecordingRepo({"documents.get": override}),  # type: ignore[arg-type]
        session_factory=_factory,
    )
    before = get_current_tenant_id()
    found = await resolver.override_for(None, organization_id=str(org), tool_name="documents.get")
    assert found is override
    assert own.info["organization_id"] == org
    assert own.context_tenant == org
    # The previous binding is restored after the lookup.
    assert get_current_tenant_id() == before


@pytest.mark.asyncio
async def test_a_failed_session_less_lookup_keeps_the_tool_specification() -> None:
    @asynccontextmanager
    async def _broken() -> Any:
        raise ConnectionError("database down")
        yield  # pragma: no cover

    resolver = ToolPolicyResolver(repository=_Repo({}), session_factory=_broken)  # type: ignore[arg-type]
    spec = _spec()
    assert await resolver.effective_spec(None, spec=spec, organization_id=str(uuid4())) is spec


def test_selection_applies_role_overrides() -> None:
    registry = ToolRegistry()
    for name in ("answer_from_context", "search_documents", "read_chunks"):
        registry.register_tool(spec=_spec(name), handler=lambda call, principal: {})
    selection = select_tools(
        registry,
        ToolSelectionInput(
            question="What does the policy say?",
            mode=AgentRuntimeMode.answer,
            scoped_document_count=0,
            roles=frozenset({"viewer"}),
            spec_max_tokens=1000,
            required_roles_overrides={"search_documents": frozenset({"owner"})},
        ),
    )
    assert selection.excluded["search_documents"] == "role"
    assert "search_documents" not in selection.tool_names


# --- the executor -------------------------------------------------------------------------


@pytest_asyncio.fixture
async def subjects(db_session: AsyncSession) -> tuple[UUID, UUID, UUID, UUID]:
    org_a = Organization(name="Policy Org A", slug="policy-org-a")
    org_b = Organization(name="Policy Org B", slug="policy-org-b")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    user_a = User(organization_id=org_a.id, external_auth_id="pol-a", email="pol-a@example.com")
    user_b = User(organization_id=org_b.id, external_auth_id="pol-b", email="pol-b@example.com")
    db_session.add_all([user_a, user_b])
    await db_session.flush()
    return org_a.id, user_a.id, org_b.id, user_b.id


async def _override(
    db_session: AsyncSession, organization_id: UUID, tool_name: str, **values: Any
) -> None:
    fields: dict[str, Any] = {
        "enabled": True,
        "approval_required": None,
        "required_roles": None,
        "max_calls_per_run": None,
        "max_input_bytes": None,
        "max_output_bytes": None,
        "timeout_ms": None,
        "max_retry_attempts": None,
    }
    fields.update(values)
    await AgentToolPolicyRepository().upsert(
        db_session,
        organization_id=organization_id,
        tool_name=tool_name,
        updated_by_user_id=None,
        **fields,
    )


def _executor(calls: list[ToolCall]) -> AgentToolExecutor:
    async def _handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        calls.append(call)
        return {"status": "ok"}

    registry = ToolRegistry()
    registry.register_tool(spec=_spec(), handler=_handler)
    return AgentToolExecutor(registry=registry)


async def _run(db_session: AsyncSession, organization_id: UUID, user_id: UUID) -> str:
    run = await AgentRunRepository().create_agent_run(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        status=AgentRunStatus.running.value,
    )
    return str(run.id)


def _call(run_id: str, organization_id: UUID, user_id: UUID) -> ToolCall:
    return ToolCall(
        run_id=run_id,
        tool_name="documents.get",
        organization_id=str(organization_id),
        user_id=str(user_id),
        arguments={"document_id": "doc-1"},
    )


@pytest.mark.asyncio
async def test_a_disabled_tool_is_refused_with_a_safe_error(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID]
) -> None:
    org, user, _, _ = subjects
    await _override(db_session, org, "documents.get", enabled=False)
    calls: list[ToolCall] = []
    run_id = await _run(db_session, org, user)
    result = await _executor(calls).execute(
        session=db_session, call=_call(run_id, org, user), principal=_principal(user, org)
    )
    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.tool_unavailable
    assert result.error.safe_message == "Tool is disabled by organization policy."
    assert result.error.details == {"tool_name": "documents.get"}
    assert calls == []
    actions = (
        (await db_session.execute(select(AuditLog.action).where(AuditLog.organization_id == org)))
        .scalars()
        .all()
    )
    assert "agent.tool_call.failed" in actions


@pytest.mark.asyncio
async def test_a_role_override_denies_a_role_the_tool_allowed(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID]
) -> None:
    org, user, _, _ = subjects
    await _override(db_session, org, "documents.get", required_roles=["admin"])
    calls: list[ToolCall] = []
    run_id = await _run(db_session, org, user)
    executor = _executor(calls)
    denied = await executor.execute(
        session=db_session, call=_call(run_id, org, user), principal=_principal(user, org)
    )
    assert denied.error is not None
    assert denied.error.code is ToolErrorCode.authorization_failed
    assert calls == []
    allowed = await executor.execute(
        session=db_session,
        call=_call(run_id, org, user),
        principal=_principal(user, org, role="admin"),
    )
    assert allowed.success is True


@pytest.mark.asyncio
async def test_budget_and_approval_overrides_apply(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID]
) -> None:
    org, user, _, _ = subjects
    await _override(db_session, org, "documents.get", max_calls_per_run=1)
    calls: list[ToolCall] = []
    executor = _executor(calls)
    run_id = await _run(db_session, org, user)
    first = await executor.execute(
        session=db_session, call=_call(run_id, org, user), principal=_principal(user, org)
    )
    assert first.success is True
    second = await executor.execute(
        session=db_session, call=_call(run_id, org, user), principal=_principal(user, org)
    )
    assert second.error is not None
    assert second.error.code is ToolErrorCode.budget_exceeded

    await _override(db_session, org, "documents.get", approval_required=True)
    other_run = await _run(db_session, org, user)
    paused = await executor.execute(
        session=db_session, call=_call(other_run, org, user), principal=_principal(user, org)
    )
    assert paused.error is not None
    assert paused.error.code is ToolErrorCode.approval_required
    approval = await AgentRunRepository().get_agent_approval(
        db_session,
        approval_id=UUID(paused.error.details["approval_id"]),
        organization_id=org,
        agent_run_id=UUID(other_run),
    )
    assert approval is not None
    assert approval.status == AgentApprovalStatus.pending.value
    assert len(calls) == 1


@pytest.mark.isolation
@pytest.mark.asyncio
async def test_another_organizations_override_never_applies(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID]
) -> None:
    org_a, user_a, org_b, user_b = subjects
    await _override(db_session, org_b, "documents.get", enabled=False)
    calls: list[ToolCall] = []
    executor = _executor(calls)
    allowed = await executor.execute(
        session=db_session,
        call=_call(await _run(db_session, org_a, user_a), org_a, user_a),
        principal=_principal(user_a, org_a),
    )
    assert allowed.success is True
    refused = await executor.execute(
        session=db_session,
        call=_call(await _run(db_session, org_b, user_b), org_b, user_b),
        principal=_principal(user_b, org_b),
    )
    assert refused.error is not None
    assert refused.error.code is ToolErrorCode.tool_unavailable
    # A caller naming another organization is refused as cross-organization; its policy
    # is never read (the principal's organization is the one resolved).
    cross = await executor.execute(
        session=db_session,
        call=_call(str(uuid4()), org_b, user_a),
        principal=_principal(user_a, org_a),
    )
    assert cross.error is not None
    assert cross.error.code is ToolErrorCode.authorization_failed
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_an_approval_only_covers_the_tool_it_was_requested_for(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID]
) -> None:
    org, user, _, _ = subjects
    await _override(db_session, org, "documents.get", approval_required=True)
    calls: list[ToolCall] = []
    executor = _executor(calls)
    run_id = await _run(db_session, org, user)
    repo = AgentRunRepository()

    async def _approved(payload: dict[str, Any]) -> str:
        approval = await repo.create_agent_approval(
            db_session,
            organization_id=org,
            agent_run_id=UUID(run_id),
            status=AgentApprovalStatus.approved.value,
            request_payload=payload,
        )
        return str(approval.id)

    other_tool = _call(run_id, org, user).model_copy(
        update={"approval_id": await _approved({"tool_name": "documents.delete"})}
    )
    refused = await executor.execute(
        session=db_session, call=other_tool, principal=_principal(user, org)
    )
    assert refused.error is not None
    assert refused.error.code is ToolErrorCode.authorization_failed
    assert calls == []

    # An approval created without a tool name (by hand) covers no tool.
    unnamed = _call(run_id, org, user).model_copy(update={"approval_id": await _approved({})})
    refused = await executor.execute(
        session=db_session, call=unnamed, principal=_principal(user, org)
    )
    assert refused.error is not None
    assert refused.error.code is ToolErrorCode.authorization_failed
    assert calls == []

    same_tool = _call(run_id, org, user).model_copy(
        update={"approval_id": await _approved({"tool_name": "documents.get"})}
    )
    allowed = await executor.execute(
        session=db_session, call=same_tool, principal=_principal(user, org)
    )
    assert allowed.success is True
    assert len(calls) == 1
