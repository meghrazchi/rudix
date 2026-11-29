"""HTTP coverage for chat session share links (create, list, revoke, view)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.models.chat_share import ChatShare
from app.models.usage import AuditLog
from tests import test_answer_shares_f259 as base

client = base.client


async def _setup(db):
    org, user, _ = await base._create_org_member(db)
    session, _, assistant = await base._create_session_and_messages(
        db, org_id=org.id, user_id=user.id, question="Q one?", answer="A one."
    )
    await db.commit()
    headers = base._auth_header(base._make_token(str(user.id), str(org.id)))
    return org, user, session, assistant, headers


@pytest.mark.asyncio
async def test_create_list_view_and_revoke_share(client, db_session):
    org, user, session, _, headers = await _setup(db_session)
    url = f"/api/v1/chat/sessions/{session.id}/shares"

    created = await client.post(url, json={"expires_in_hours": 2}, headers=headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["session_id"] == str(session.id)
    assert body["shared_by_user_id"] == str(user.id)
    assert body["is_revoked"] is False
    assert body["token"]
    expires = datetime.fromisoformat(body["expires_at"])
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    assert (
        timedelta(hours=1, minutes=50) < expires - datetime.now(UTC) < timedelta(hours=2, minutes=1)
    )

    forever = await client.post(url, json={}, headers=headers)
    assert forever.status_code == 201
    assert forever.json()["expires_at"] is None

    listed = await client.get(url, headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 2
    assert {i["share_id"] for i in listed.json()["items"]} == {
        body["share_id"],
        forever.json()["share_id"],
    }

    shared = await client.get(f"/api/v1/chat/shared/{body['token']}", headers=headers)
    assert shared.status_code == 200, shared.text
    view = shared.json()
    assert view["session_id"] == str(session.id)
    assert view["total_messages"] == 2
    assert [m["role"] for m in view["messages"]] == ["user", "assistant"]
    assert view["messages"][1]["content"] == "A one."

    actions = (
        (
            await db_session.execute(
                select(AuditLog.action).where(AuditLog.organization_id == org.id)
            )
        )
        .scalars()
        .all()
    )
    assert "chat.session.shared" in actions
    assert "chat.session.share.viewed" in actions

    revoke = await client.delete(f"{url}/{body['share_id']}", headers=headers)
    assert revoke.status_code == 204
    # revoking is idempotent for the owner
    again = await client.delete(f"{url}/{body['share_id']}", headers=headers)
    assert again.status_code == 204
    missing = await client.delete(f"{url}/{uuid4()}", headers=headers)
    assert missing.status_code == 404 and missing.json()["detail"] == "Share not found"
    gone = await client.get(f"/api/v1/chat/shared/{body['token']}", headers=headers)
    assert gone.status_code == 404
    assert gone.json()["detail"] == "Share link not found, expired, or revoked."
    after = await client.get(url, headers=headers)
    assert after.json()["total"] == 1
    assert "chat.session.share.revoked" in (
        (
            await db_session.execute(
                select(AuditLog.action).where(AuditLog.organization_id == org.id)
            )
        )
        .scalars()
        .all()
    )


@pytest.mark.asyncio
async def test_share_limits_and_invalid_ids(client, db_session):
    _, _, session, _, headers = await _setup(db_session)
    url = f"/api/v1/chat/sessions/{session.id}/shares"
    for _ in range(10):
        assert (await client.post(url, json={}, headers=headers)).status_code == 201
    over = await client.post(url, json={}, headers=headers)
    assert over.status_code == 422
    assert "Maximum of 10 active share links" in over.json()["detail"]

    ghost = uuid4()
    for method, path in [
        ("post", f"/api/v1/chat/sessions/{ghost}/shares"),
        ("get", f"/api/v1/chat/sessions/{ghost}/shares"),
        ("post", "/api/v1/chat/sessions/not-a-uuid/shares"),
        ("get", "/api/v1/chat/sessions/not-a-uuid/shares"),
    ]:
        kwargs = {"headers": headers}
        if method == "post":
            kwargs["json"] = {}
        r = await getattr(client, method)(path, **kwargs)
        assert r.status_code == 404, path
        assert r.json()["detail"] == "Chat session not found"

    r = await client.delete(f"{url}/not-a-uuid", headers=headers)
    assert r.status_code == 404 and r.json()["detail"] == "Share not found"
    r = await client.post(url, json={"expires_in_hours": 0}, headers=headers)
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_share_isolation_between_users_and_orgs(client, db_session):
    org, _owner, session, _, headers = await _setup(db_session)
    other_org, other_user, _ = await base._create_org_member(db_session)
    # a second member of the same org is not the session owner
    from app.models.organization_member import OrganizationMember
    from app.models.user import User

    teammate = User(
        id=uuid4(), email=f"t-{uuid4().hex[:6]}@example.com", display_name="T", auth_provider="app"
    )
    db_session.add(teammate)
    await db_session.flush()
    db_session.add(
        OrganizationMember(id=uuid4(), organization_id=org.id, user_id=teammate.id, role="member")
    )
    await db_session.commit()

    url = f"/api/v1/chat/sessions/{session.id}/shares"
    created = await client.post(url, json={}, headers=headers)
    token = created.json()["token"]
    share_id = created.json()["share_id"]

    mate_h = base._auth_header(base._make_token(str(teammate.id), str(org.id)))
    other_h = base._auth_header(base._make_token(str(other_user.id), str(other_org.id)))

    # teammate cannot create/list/revoke shares on someone else's session
    assert (await client.post(url, json={}, headers=mate_h)).status_code == 404
    assert (await client.get(url, headers=mate_h)).status_code == 404
    assert (await client.delete(f"{url}/{share_id}", headers=mate_h)).status_code == 404

    # but teammate in the same org can view via token; foreign org cannot
    ok = await client.get(f"/api/v1/chat/shared/{token}", headers=mate_h)
    assert ok.status_code == 200
    denied = await client.get(f"/api/v1/chat/shared/{token}", headers=other_h)
    assert denied.status_code == 404
    assert (await client.delete(f"{url}/{share_id}", headers=other_h)).status_code == 404

    # still active after the foreign revoke attempt
    assert (await client.get(f"/api/v1/chat/shared/{token}", headers=headers)).status_code == 200


@pytest.mark.asyncio
async def test_expired_share_is_not_viewable(client, db_session):
    _, _, session, _, headers = await _setup(db_session)
    created = await client.post(
        f"/api/v1/chat/sessions/{session.id}/shares", json={"expires_in_hours": 1}, headers=headers
    )
    token = created.json()["token"]
    share = (
        await db_session.execute(select(ChatShare).where(ChatShare.token == token))
    ).scalar_one()
    share.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.commit()

    r = await client.get(f"/api/v1/chat/shared/{token}", headers=headers)
    assert r.status_code == 404
    assert r.json()["detail"] == "Share link not found, expired, or revoked."


@pytest.mark.asyncio
async def test_expired_share_is_not_listed_as_active(client, db_session):
    _, _, session, _, headers = await _setup(db_session)
    url = f"/api/v1/chat/sessions/{session.id}/shares"
    created = await client.post(url, json={"expires_in_hours": 1}, headers=headers)
    share = (
        await db_session.execute(
            select(ChatShare).where(ChatShare.token == created.json()["token"])
        )
    ).scalar_one()
    share.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.commit()
    listed = await client.get(url, headers=headers)
    assert listed.json()["total"] == 0


@pytest.mark.asyncio
async def test_expired_shares_do_not_count_toward_the_cap(client, db_session):
    _, _, session, _, headers = await _setup(db_session)
    url = f"/api/v1/chat/sessions/{session.id}/shares"
    for _ in range(10):
        assert (await client.post(url, json={}, headers=headers)).status_code == 201
    assert (await client.post(url, json={}, headers=headers)).status_code == 422
    shares = (
        (await db_session.execute(select(ChatShare).where(ChatShare.chat_session_id == session.id)))
        .scalars()
        .all()
    )
    shares[0].expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db_session.commit()
    listed = await client.get(url, headers=headers)
    assert listed.json()["total"] == 9
    assert (await client.post(url, json={}, headers=headers)).status_code == 201
