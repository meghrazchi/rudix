"""``/security/sessions`` with real session rows, the caller's own only (0.9.0, R09-02)."""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    bearer,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_api_key,
    seed_member,
    seed_org,
    seed_session_row,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import OrganizationRole

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]


async def test_list_shows_the_callers_sessions_only(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    other = await seed_member(db_session, organization=org)
    current = (await login(mfa_client, user)).json()
    await seed_session_row(db_session, user, org.id)
    await seed_session_row(db_session, other, org.id)
    response = await mfa_client.get(
        f"{API}/security/sessions", headers=bearer(current["access_token"])
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 2
    currents = [item for item in items if item["is_current"]]
    assert [item["id"] for item in currents] == [current["session_id"]]
    seeded = next(item for item in items if not item["is_current"])
    assert seeded["device"] == "Chrome on Linux"
    assert seeded["ip_address"] == "203.0.113.9"
    assert seeded["created_at"] is not None


async def test_revoke_one_session_of_my_own_only(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    other = await seed_member(db_session, organization=org)
    current = (await login(mfa_client, user)).json()
    headers = bearer(current["access_token"])
    mine_access, _ = await seed_session_row(db_session, user, org.id)
    theirs_access, _ = await seed_session_row(db_session, other, org.id)
    listed = (await mfa_client.get(f"{API}/security/sessions", headers=headers)).json()["items"]
    mine = next(item["id"] for item in listed if not item["is_current"])
    theirs = (
        await mfa_client.get(f"{API}/security/sessions", headers=bearer(theirs_access))
    ).json()["items"][0]["id"]

    assert (
        await mfa_client.delete(f"{API}/security/sessions/{theirs}", headers=headers)
    ).status_code == 404
    assert (
        await mfa_client.delete(f"{API}/security/sessions/not-a-uuid", headers=headers)
    ).status_code == 404
    assert (
        await mfa_client.delete(f"{API}/security/sessions/{uuid4()}", headers=headers)
    ).status_code == 404
    own_current = await mfa_client.delete(
        f"{API}/security/sessions/{current['session_id']}", headers=headers
    )
    assert own_current.status_code == 409
    revoked = await mfa_client.delete(f"{API}/security/sessions/{mine}", headers=headers)
    assert revoked.status_code == 204
    assert (
        await mfa_client.get(f"{API}/auth/session", headers=bearer(mine_access))
    ).status_code == 401
    assert (
        await mfa_client.get(f"{API}/auth/session", headers=bearer(theirs_access))
    ).status_code == 200


async def test_revoke_all_keeps_the_current_session_and_counts(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    other = await seed_member(db_session, organization=org)
    current = (await login(mfa_client, user)).json()
    headers = bearer(current["access_token"])
    first, _ = await seed_session_row(db_session, user, org.id)
    await seed_session_row(db_session, user, org.id)
    theirs, _ = await seed_session_row(db_session, other, org.id)
    response = await mfa_client.post(f"{API}/security/sessions/revoke-all", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"revoked_count": 2}
    assert (await mfa_client.get(f"{API}/auth/session", headers=headers)).status_code == 200
    assert (await mfa_client.get(f"{API}/auth/session", headers=bearer(first))).status_code == 401
    assert (await mfa_client.get(f"{API}/auth/session", headers=bearer(theirs))).status_code == 200
    again = await mfa_client.post(f"{API}/security/sessions/revoke-all", headers=headers)
    assert again.json() == {"revoked_count": 0}


async def test_api_key_principals_have_no_sessions(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    raw = await seed_api_key(db_session, org.id, user, ["documents:read"])
    listed = await mfa_client.get(f"{API}/security/sessions", headers=bearer(raw))
    assert listed.status_code == 200
    assert listed.json() == {"items": []}
    revoked = await mfa_client.post(f"{API}/security/sessions/revoke-all", headers=bearer(raw))
    assert revoked.json() == {"revoked_count": 0}
