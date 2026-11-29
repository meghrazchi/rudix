# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.interfaces.http import team as team_http
from app.models.enums import OrganizationRole
from app.models.organization_invitation import OrganizationInvitation

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/team/members"


@pytest.fixture(autouse=True)
def _no_email(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    import app.workers.email_tasks as email_tasks

    sent: list[dict[str, object]] = []
    monkeypatch.setattr(email_tasks, "dispatch_email", lambda **kw: sent.append(kw))
    return sent


@pytest.mark.asyncio
async def test_list_filters_by_member_status(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    owner, _org, headers = await seed_principal(db_session, OrganizationRole.owner)
    invite = await cov_client.post(
        f"{BASE}/invite",
        headers=headers,
        json={"email": "new.person@example.com", "role": "member"},
    )
    assert invite.status_code == 201
    assert invite.json()["invited"] is True

    invited = await cov_client.get(BASE, headers=headers, params={"status": "invited"})
    assert [m["email"] for m in invited.json()["items"]] == ["new.person@example.com"]
    active = await cov_client.get(BASE, headers=headers, params={"status": "active"})
    assert [m["email"] for m in active.json()["items"]] == [owner.email]


@pytest.mark.asyncio
async def test_reinviting_pending_email_revokes_previous_invitation(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    body = {"email": "pending@example.com", "role": "member"}
    assert (await cov_client.post(f"{BASE}/invite", headers=headers, json=body)).status_code == 201
    assert (await cov_client.post(f"{BASE}/invite", headers=headers, json=body)).status_code == 201

    rows = (
        (
            await db_session.execute(
                select(OrganizationInvitation)
                .where(OrganizationInvitation.organization_id == org.id)
                .order_by(OrganizationInvitation.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert sorted(r.status for r in rows) == ["pending", "revoked"]


_ORIGINAL_GET_MEMBER = team_http.team_repository.get_member


def _vanishing_after(first_calls: int, monkeypatch: pytest.MonkeyPatch) -> None:
    original = _ORIGINAL_GET_MEMBER
    calls = {"n": 0}

    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] > first_calls:
            return None
        return await original(*args, **kwargs)

    monkeypatch.setattr(team_http.team_repository, "get_member", wrapper)


@pytest.mark.asyncio
async def test_invite_fails_safely_when_member_cannot_be_reloaded(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.owner)
    _vanishing_after(0, monkeypatch)
    resp = await cov_client.post(
        f"{BASE}/invite", headers=headers, json={"email": "ghost@example.com", "role": "member"}
    )
    assert resp.status_code == 500
    assert resp.json()["detail"] == "Failed to load invited member"


@pytest.mark.asyncio
async def test_role_and_deactivate_404_when_member_disappears_after_write(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    target, _ = await seed_user(db_session, org, OrganizationRole.member)
    member_id = (
        await cov_client.get(BASE, headers=headers, params={"search": target.email})
    ).json()["items"][0]["member_id"]

    _vanishing_after(1, monkeypatch)
    role = await cov_client.patch(
        f"{BASE}/{member_id}/role", headers=headers, json={"role": "viewer"}
    )
    assert role.status_code == 404
    assert role.json()["detail"] == "Member not found"
    _vanishing_after(1, monkeypatch)
    deactivate = await cov_client.post(f"{BASE}/{member_id}/deactivate", headers=headers)
    assert deactivate.status_code == 404
    assert deactivate.json()["detail"] == "Member not found"


@pytest.mark.asyncio
async def test_set_password_404_when_member_has_no_user_record(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.owner)

    async def orphan(*_a: Any, **_k: Any) -> Any:
        return SimpleNamespace(id=uuid4(), user=None)

    monkeypatch.setattr(team_http.team_repository, "get_member", orphan)
    resp = await cov_client.post(
        f"{BASE}/{uuid4()}/set-password",
        headers=headers,
        json={"password": "a-Strong-passphrase-1"},
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == "User record not found"
