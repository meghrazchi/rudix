"""Agent run routes and workers follow the ``agents:use`` permission of the role matrix."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.application.agents import worker_execution
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas import AgentRuntimeRequest
from app.interfaces.http import agent_runs as agent_runs_api
from app.models.custom_role import CustomRole, CustomRolePermission
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.permissions import ROLE_PERMISSIONS, PermissionType
from tests import test_agent_runs_api as base
from tests.test_agent_run_access import _headers
from tests.test_agent_runs_api_cov import RUNS, _run

agent_runs_client = base.agent_runs_client
MAY_RUN = {
    role.value: PermissionType.agents_use in ROLE_PERMISSIONS[role.value]
    for role in OrganizationRole
}
CREATE = {"agentic_mode": True, "request": {"objective": "Answer the policy question"}}
PREVIEW = {
    "workflow_type": "policy_comparison",
    "request": {"objective": "Answer the policy question"},
}


async def _give_custom_role(
    db: AsyncSession, *, user_id: UUID, organization_id: UUID, permissions: list[str]
) -> None:
    role = CustomRole(organization_id=organization_id, name="Agent operator", base_role=None)
    db.add(role)
    await db.flush()
    db.add_all(CustomRolePermission(custom_role_id=role.id, permission=p) for p in permissions)
    await db.execute(
        update(OrganizationMember)
        .where(OrganizationMember.user_id == user_id)
        .values(custom_role_id=role.id)
    )
    await db.commit()


def test_the_matrix_lets_every_workspace_role_run_agents() -> None:
    assert {role for role, allowed in MAY_RUN.items() if allowed} == {
        "owner",
        "admin",
        "member",
        "viewer",
        "reviewer",
        "developer",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("role", list(OrganizationRole))
async def test_run_routes_follow_the_role_matrix(
    agent_runs_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    role: OrganizationRole,
    strict: bool,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_authorization_enforcement", strict)
    monkeypatch.setattr(agent_runs_api, "agent_runtime", base._build_test_runtime())
    user, org, _ = await base._seed_principal(db_session, role=role)
    headers = _headers(user, org)
    allowed = MAY_RUN[role.value]

    created = await agent_runs_client.post(RUNS, headers=headers, json=CREATE)
    assert created.status_code == (201 if allowed else 403), created.text
    assert (await agent_runs_client.get(RUNS, headers=headers)).status_code == (
        200 if allowed else 403
    )
    preview = await agent_runs_client.post(
        "/api/v1/agent/workflows/preview", headers=headers, json=PREVIEW
    )
    assert preview.status_code == (403 if not allowed else 200), preview.text

    # Viewers only read their runs; the other roles also cancel, export, and share them.
    changes = 200 if allowed and role is not OrganizationRole.viewer else 403
    run = await _run(db_session, user, org, status="running")
    export = await agent_runs_client.get(f"{RUNS}/{run.id}/trace/export", headers=headers)
    assert export.status_code == changes, export.text
    cancel = await agent_runs_client.post(f"{RUNS}/{run.id}/cancel", headers=headers)
    assert cancel.status_code == changes, cancel.text
    share = await agent_runs_client.post(f"{RUNS}/{run.id}/trace/share", headers=headers, json={})
    assert share.status_code == changes, share.text


@pytest.mark.asyncio
async def test_a_custom_role_grants_runs(
    agent_runs_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_runs_api, "agent_runtime", base._build_test_runtime())
    user, org, _ = await base._seed_principal(db_session, role=OrganizationRole.billing_admin)
    headers = _headers(user, org)
    await _give_custom_role(
        db_session, user_id=user.id, organization_id=org.id, permissions=["agents:use"]
    )

    created = await agent_runs_client.post(RUNS, headers=headers, json=CREATE)
    assert created.status_code == 201, created.text
    run = await _run(db_session, user, org, status="running")
    cancel = await agent_runs_client.post(f"{RUNS}/{run.id}/cancel", headers=headers)
    assert cancel.status_code == 200, cancel.text


@pytest.mark.asyncio
@pytest.mark.parametrize("role", list(OrganizationRole))
async def test_workers_check_the_same_permission(
    db_session: AsyncSession, role: OrganizationRole
) -> None:
    user, org, _ = await base._seed_principal(db_session, role=role)
    run = await _run(db_session, user, org, status="queued")
    no_specs = SimpleNamespace(_registry=SimpleNamespace(get_spec=lambda _name: None))

    async def rebuilt() -> AuthenticatedPrincipal | None:
        return await worker_execution.rebuild_principal(
            db_session,
            run=run,
            request=AgentRuntimeRequest(objective="Answer the policy question"),
            runtime=no_specs,  # type: ignore[arg-type]
        )

    principal = await rebuilt()
    assert (principal is not None) is MAY_RUN[role.value]
    if principal is None:
        await _give_custom_role(
            db_session, user_id=user.id, organization_id=org.id, permissions=["agents:use"]
        )
        granted = await rebuilt()
        assert granted is not None and granted.roles == [role.value]


@pytest.mark.asyncio
async def test_workers_refuse_a_person_who_left(db_session: AsyncSession) -> None:
    user, org, _ = await base._seed_principal(db_session)
    run = await _run(db_session, user, org, status="queued")
    await db_session.execute(
        delete(OrganizationMember).where(OrganizationMember.user_id == user.id)
    )
    assert (
        await worker_execution.rebuild_principal(
            db_session,
            run=run,
            request=AgentRuntimeRequest(objective="Answer the policy question"),
            runtime=SimpleNamespace(),  # type: ignore[arg-type]
        )
        is None
    )
