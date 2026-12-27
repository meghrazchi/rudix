"""One owner rule on every agent run route: own runs, all runs for owner and admin."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.token_codec import create_app_access_token
from app.interfaces.http import agent_runs as agent_runs_api
from app.models.agent import AgentRun
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.user import User
from tests import test_agent_runs_api as base
from tests.test_agent_runs_api_cov import RUNS, _approval, _run

agent_runs_client = base.agent_runs_client


@pytest.fixture(autouse=True)
def _stream_reads_the_test_session(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    @asynccontextmanager
    async def _session() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr(agent_runs_api, "stream_session_factory", lambda: _session)


RUN_ROUTES = [
    ("GET", ""),
    ("GET", "/stream"),
    ("GET", "/trace"),
    ("GET", "/trace/export"),
    ("POST", "/trace/share"),
    ("POST", "/cancel"),
]


def _headers(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return base._auth_headers(token=token, organization_id=str(org.id))


async def _call(client: AsyncClient, method: str, url: str, headers: dict[str, str]):
    return await client.request(method, url, headers=headers, json={} if method == "POST" else None)


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "suffix"), RUN_ROUTES)
async def test_run_routes_apply_the_owner_rule(
    agent_runs_client: AsyncClient, db_session: AsyncSession, method: str, suffix: str
) -> None:
    starter, org, _ = await base._seed_principal(db_session, role=OrganizationRole.member)
    colleague = await base._seed_user_for_org(
        db_session, organization=org, role=OrganizationRole.member
    )
    admin = await base._seed_user_for_org(db_session, organization=org, role=OrganizationRole.admin)
    owner = await base._seed_user_for_org(db_session, organization=org, role=OrganizationRole.owner)

    for user, expected in ((colleague, 404), (starter, 200), (admin, 200), (owner, 200)):
        run = await _run(
            db_session, starter, org, status="running" if suffix == "/cancel" else "completed"
        )
        run_id = run.id
        response = await _call(
            agent_runs_client, method, f"{RUNS}/{run_id}{suffix}", _headers(user, org)
        )
        assert response.status_code == expected, (user.email, response.text)
        if expected == 404:
            assert response.json()["detail"] == "Agent run not found"
            unchanged = await db_session.get(AgentRun, run_id, populate_existing=True)
            assert unchanged is not None and unchanged.status == run.status


@pytest.mark.asyncio
async def test_run_without_a_starter_is_visible_to_owner_and_admin_only(
    agent_runs_client: AsyncClient, db_session: AsyncSession
) -> None:
    member, org, _ = await base._seed_principal(db_session, role=OrganizationRole.member)
    admin = await base._seed_user_for_org(db_session, organization=org, role=OrganizationRole.admin)
    run = await _run(db_session, member, org, status="completed")
    run.user_id = None
    await db_session.commit()

    url = f"{RUNS}/{run.id}"
    assert (await agent_runs_client.get(url, headers=_headers(member, org))).status_code == 404
    assert (await agent_runs_client.get(url, headers=_headers(admin, org))).status_code == 200


@pytest.mark.asyncio
async def test_approval_routes_stay_with_owner_and_admin(
    agent_runs_client: AsyncClient, db_session: AsyncSession
) -> None:
    starter, org, _ = await base._seed_principal(db_session, role=OrganizationRole.member)
    run = await _run(db_session, starter, org, status="waiting_approval")
    approval = await _approval(db_session, starter, org, run)
    headers = _headers(starter, org)

    for url, body in (
        (f"{RUNS}/{run.id}/approvals", {}),
        (f"{RUNS}/{run.id}/approvals/{approval.id}/decision", {"status": "approved"}),
        (f"{RUNS}/{run.id}/approvals/{approval.id}/comment", {"comment": "ok"}),
    ):
        response = await agent_runs_client.post(url, headers=headers, json=body)
        assert response.status_code == 403, url
    queue = await agent_runs_client.get("/api/v1/agent/approvals", headers=headers)
    assert queue.status_code == 403


@pytest.mark.asyncio
async def test_admin_adds_and_decides_approvals_on_a_colleagues_run(
    agent_runs_client: AsyncClient, db_session: AsyncSession
) -> None:
    starter, org, _ = await base._seed_principal(db_session, role=OrganizationRole.member)
    admin = await base._seed_user_for_org(db_session, organization=org, role=OrganizationRole.admin)
    headers = _headers(admin, org)

    waiting = await _run(db_session, starter, org, status="waiting_approval")
    created = await agent_runs_client.post(
        f"{RUNS}/{waiting.id}/approvals", headers=headers, json={}
    )
    assert created.status_code == 201, created.text
    assert created.json()["expires_at"] is None

    # A decision on a run that is not waiting is stored and leaves the run alone.
    running = await _run(db_session, starter, org, status="running")
    approval = await _approval(db_session, starter, org, running)
    decided = await agent_runs_client.post(
        f"{RUNS}/{running.id}/approvals/{approval.id}/decision",
        headers=headers,
        json={"status": "rejected"},
    )
    assert decided.status_code == 200, decided.text
    await db_session.refresh(running)
    assert running.status == "running"
