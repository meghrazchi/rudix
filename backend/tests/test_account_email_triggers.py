"""Which change of an account sends which email, over HTTP. The worker side has its own tests."""

from __future__ import annotations

import re
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    PASSWORD,
    bearer,
    fresh_code,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    require_mfa,
    seed_member,
    seed_org,
    signed_in_enrolled,
    step_up_token,
    wrong_code,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.step_up import STEP_UP_HEADER
from app.core.config import settings
from app.domains.email.account import queue
from app.models.custom_role import CustomRole
from app.models.enums import OrganizationRole
from app.models.organization_invitation import OrganizationInvitation
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.account_email_support import (
    kinds,
    published,  # noqa: F401 - fixture
    queued_rows,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]
NEW_PASSWORD = "a-brand-new-password-7"


async def _member_id(db: AsyncSession, user_id: Any) -> str:
    row = await db.execute(
        select(OrganizationMember.id).where(OrganizationMember.user_id == user_id)
    )
    return str(row.scalar_one())


async def _team(client: AsyncClient, db: AsyncSession) -> tuple[User, dict[str, str], User, str]:
    org = await seed_org(db)
    owner = await seed_member(db, organization=org, role=OrganizationRole.owner)
    member = await seed_member(db, organization=org)
    token = (await login(client, owner)).json()["access_token"]
    path = f"{API}/team/members/{await _member_id(db, member.id)}"
    return owner, bearer(token), member, path


async def test_role_change(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    owner, headers, member, path = await _team(mfa_client, db_session)
    custom = CustomRole(organization_id=owner.organization_id, name="Team lead", permissions=[])
    db_session.add(custom)
    await db_session.commit()
    ids = str(owner.id), str(member.id), str(custom.id)
    for body in (
        {"role": "member"},  # the role it has already
        {"role": "viewer"},
        {"role": "viewer"},
        {"role": "viewer", "custom_role_id": ids[2]},
    ):
        changed = await mfa_client.patch(f"{path}/role", headers=headers, json=body)
        assert changed.status_code == 200, changed.text
    assert kinds(published) == ["role_changed", "role_changed"]
    assert {call["user_id"] for call in published} == {ids[1]}
    assert published[0]["details"] == {
        "actor_id": ids[0],
        "old_role": "member",
        "new_role": "viewer",
    }
    assert published[1]["details"]["new_role_custom_id"] == ids[2]


async def test_password_set_by_an_admin_and_removal(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    _, headers, member, path = await _team(mfa_client, db_session)
    member_id = str(member.id)
    done = await mfa_client.post(
        f"{path}/set-password", headers=headers, json={"password": NEW_PASSWORD}
    )
    assert done.status_code == 200, done.text
    assert (await mfa_client.delete(path, headers=headers)).status_code == 200
    assert kinds(published) == ["password_set_by_admin", "member_removed"]
    assert {call["user_id"] for call in published} == {member_id}
    assert NEW_PASSWORD not in str(published)


async def test_a_failed_request_sends_nothing(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    _, headers, _, _ = await _team(mfa_client, db_session)
    for method, path in (("DELETE", ""), ("POST", "/deactivate"), ("POST", "/reactivate")):
        response = await mfa_client.request(
            method, f"{API}/team/members/{uuid4()}{path}", headers=headers
        )
        assert response.status_code == 404
    assert published == [] and await queued_rows(db_session) == []


async def test_changing_the_own_password(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_member(db_session)
    user_id = str(user.id)
    headers = bearer((await login(mfa_client, user)).json()["access_token"])
    url = f"{API}/security/change-password"
    wrong = {"current_password": "not-it-at-all", "new_password": NEW_PASSWORD}
    wrong["confirm_new_password"] = NEW_PASSWORD
    assert (await mfa_client.post(url, headers=headers, json=wrong)).status_code >= 400
    assert published == []
    right = {**wrong, "current_password": PASSWORD}
    changed = await mfa_client.post(url, headers=headers, json=right)
    assert changed.status_code == 204, changed.text
    assert kinds(published) == ["password_changed"]
    assert published[0]["user_id"] == user_id


async def test_two_step_verification(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    assert kinds(published) == ["mfa_enabled"]
    headers = bearer(enrolled.access_token)
    token = await step_up_token(mfa_client, db_session, enrolled)
    fresh = await mfa_client.post(
        f"{API}/auth/mfa/recovery-codes/regenerate", headers={**headers, STEP_UP_HEADER: token}
    )
    assert fresh.status_code == 200, fresh.text
    codes = fresh.json()["recovery_codes"]
    token = await step_up_token(mfa_client, db_session, enrolled, recovery_code=codes[0])
    off = await mfa_client.request(
        "DELETE", f"{API}/auth/mfa/totp", headers={**headers, STEP_UP_HEADER: token}
    )
    assert off.status_code in (200, 204), off.text
    assert kinds(published) == ["mfa_enabled", "recovery_codes_regenerated", "mfa_disabled"]
    assert not any(code in str(published) for code in codes)


async def test_two_step_verification_set_up_while_signing_in(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_member(db_session)
    await require_mfa(db_session, user.organization_id)
    challenge = (await login(mfa_client, user)).json()
    started = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/start", json={"challenge_token": challenge["challenge_token"]}
    )
    assert started.status_code == 200, started.text
    code = await fresh_code(db_session, user.id, started.json()["secret"])
    confirmed = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/confirm",
        json={"challenge_token": challenge["challenge_token"], "code": code},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert kinds(published) == ["mfa_enabled"]


async def test_lock_after_failed_sign_ins_is_told_once(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_member(db_session)
    user_id = str(user.id)
    for _ in range(4):
        await login(mfa_client, user, "wrong-password")
    assert await queued_rows(db_session) == []
    for _ in range(3):
        await login(mfa_client, user, "wrong-password")
    # The lock ends and somebody goes on trying: no second email in the same window.
    user.account_locked_until = None
    await db_session.commit()
    await login(mfa_client, user, "wrong-password")
    rows = await queued_rows(db_session)
    assert [(row.kwargs["kind"], row.kwargs["user_id"]) for row in rows] == [
        ("account_locked", user_id)
    ]
    assert published == []


@pytest.mark.parametrize("factor", ["password", "code"])
async def test_lock_while_confirming_who_you_are(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
    factor: str,
) -> None:
    user = await seed_member(db_session)
    if factor == "password":
        headers = bearer((await login(mfa_client, user)).json()["access_token"])
        url, body = f"{API}/auth/reauthenticate", {"password": "wrong-password"}
    else:
        enrolled = await signed_in_enrolled(mfa_client, db_session, user)
        headers = bearer(enrolled.access_token)
        url, body = f"{API}/auth/mfa/step-up", {"code": wrong_code(enrolled.secret)}
    for _ in range(5):
        response = await mfa_client.post(url, headers=headers, json=body)
        assert response.status_code in (400, 401), response.text
    assert [row.kwargs["kind"] for row in await queued_rows(db_session)][-1] == "account_locked"


async def test_lock_while_setting_up_at_sign_in(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_member(db_session)
    await require_mfa(db_session, user.organization_id)
    user.failed_login_attempts = 4
    await db_session.commit()
    challenge = (await login(mfa_client, user)).json()
    started = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/start", json={"challenge_token": challenge["challenge_token"]}
    )
    user.failed_login_attempts = 4
    await db_session.commit()
    refused = await mfa_client.post(
        f"{API}/auth/mfa/enrolment/confirm",
        json={
            "challenge_token": challenge["challenge_token"],
            "code": wrong_code(started.json()["secret"]),
        },
    )
    assert refused.status_code >= 400
    assert [row.kwargs["kind"] for row in await queued_rows(db_session)] == ["account_locked"]


async def test_new_api_key_and_service_token(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    owner, headers, _, _ = await _team(mfa_client, db_session)
    owner_id = str(owner.id)
    key = await mfa_client.post(f"{API}/admin/api-keys", headers=headers, json={"name": "Export"})
    assert key.status_code == 201, key.text
    base = f"{API}/admin/service-accounts"
    account = await mfa_client.post(base, headers=headers, json={"name": "Bot"})
    assert account.status_code == 201, account.text
    body = account.json()
    account_id = body.get("service_account_id") or body.get("account_id") or body["id"]
    token = await mfa_client.post(
        f"{base}/{account_id}/tokens", headers=headers, json={"name": "Nightly"}
    )
    assert token.status_code == 201, token.text
    assert kinds(published) == ["api_key_created", "service_token_created"]
    assert {call["user_id"] for call in published} == {owner_id}
    assert not re.search(r"rudix_|svc_", str(published))


async def test_deleting_the_own_account(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    direct: list[dict[str, Any]] = []
    monkeypatch.setattr(queue, "_publish", direct.append)
    user = await seed_member(db_session)
    user.preferences_json = '{"language": "de"}'
    await db_session.commit()
    address = user.email
    headers = bearer((await login(mfa_client, user)).json()["access_token"])
    gone = await mfa_client.delete(f"{API}/me", headers=headers)
    assert gone.status_code == 204, gone.text
    assert kinds(direct) == ["account_deleted"]
    assert direct[0]["recipient"] == {"email": address, "name": "MFA User", "language": "de"}
    # Nothing about the person stays behind in the queue table.
    assert await queued_rows(db_session) == []


async def test_nothing_is_queued_while_email_is_off(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "email_enabled", False)
    _, headers, _, path = await _team(mfa_client, db_session)
    assert (await mfa_client.post(f"{path}/deactivate", headers=headers)).status_code == 200
    assert published == [] and await queued_rows(db_session) == []


async def test_resending_an_invitation(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    _, headers, _, _ = await _team(mfa_client, db_session)
    invited = await mfa_client.post(
        f"{API}/team/members/invite",
        headers=headers,
        json={"email": "new.person@example.com", "role": "member", "name": "New Person"},
    )
    assert invited.status_code == 201, invited.text
    invitation = (await db_session.execute(select(OrganizationInvitation))).scalar_one()
    first_hash = invitation.token_hash
    invitation.last_sent_at = None
    user = (
        await db_session.execute(select(User).where(User.email == "new.person@example.com"))
    ).scalar_one()
    invitation_id, user_id = str(invitation.id), str(user.id)
    await db_session.commit()
    url = f"{API}/team/invitations/{invitation_id}/resend"
    assert (await mfa_client.post(url, headers=headers)).status_code == 200
    assert [(call["kind"], call["user_id"]) for call in published] == [("invite", user_id)] * 2
    assert published[1]["details"] == {"invitation_id": invitation_id}
    await db_session.refresh(invitation)
    assert invitation.token_hash != first_hash
    # The account was removed meanwhile: there is nobody to write to.
    invitation.email, invitation.last_sent_at = "nobody@example.com", None
    await db_session.commit()
    assert (await mfa_client.post(url, headers=headers)).status_code == 200
    assert len(published) == 2
