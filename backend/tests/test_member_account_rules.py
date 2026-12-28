"""Team member rules: who may change an account, what ends with it, and what stays the same."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from mfa_support import (
    API,
    PASSWORD,
    add_membership,
    bearer,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_member,
    seed_org,
    seed_session_row,
    signed_in_enrolled,
    step_up_token,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.step_up import STEP_UP_HEADER
from app.core.config import settings
from app.domains.team.services import member_account
from app.domains.team.services.invitation_service import hash_invite_token
from app.domains.team.services.team_service import TeamService
from app.models.auth_session import AuthRefreshSession
from app.models.custom_role import CustomRole, CustomRolePermission
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_invitation import OrganizationInvitation
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User
from tests.account_email_support import kinds, published  # noqa: F401 - fixture

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]

MEMBERS = f"{API}/team/members"
NEW_PASSWORD = "set-by-the-admin-1"


async def _membership(db: AsyncSession, user_id: UUID, org_id: UUID) -> OrganizationMember:
    row = await db.execute(
        select(OrganizationMember)
        .where(OrganizationMember.user_id == user_id, OrganizationMember.organization_id == org_id)
        .execution_options(populate_existing=True)
    )
    return row.scalar_one()


async def _path(db: AsyncSession, user: User, org: Organization) -> str:
    return f"{MEMBERS}/{(await _membership(db, user.id, org.id)).id}"


async def _signed_in(client: AsyncClient, user: User) -> dict[str, str]:
    response = await login(client, user)
    assert response.status_code == 200, response.text
    return bearer(response.json()["access_token"])


async def _revoked(db: AsyncSession, user_id: UUID) -> list[str | None]:
    """Of every organization, not only the one of the last request."""
    rows = await db.execute(
        select(AuthRefreshSession.revoked_reason)
        .where(AuthRefreshSession.user_id == user_id)
        .execution_options(bypass_tenant_guard=True)
    )
    return list(rows.scalars())


async def _active(db: AsyncSession, user_id: UUID) -> bool:
    return bool(await db.scalar(select(User.is_active).where(User.id == user_id)))


async def _audited(db: AsyncSession, action: str) -> list[AuditLog]:
    return list((await db.execute(select(AuditLog).where(AuditLog.action == action))).scalars())


# Deactivate


async def test_deactivating_ends_the_sessions_of_every_organization(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    home, other = await seed_org(db_session), await seed_org(db_session)
    admin = await seed_member(db_session, organization=home, role=OrganizationRole.admin)
    member = await seed_member(db_session, organization=home)
    await add_membership(db_session, member, other, OrganizationRole.member)
    for org in (home, other):
        await seed_session_row(db_session, member, org.id)
    path, member_id = await _path(db_session, member, home), member.id
    headers = await _signed_in(mfa_client, admin)
    done = await mfa_client.post(f"{path}/deactivate", headers=headers)
    assert (done.status_code, done.json()["is_active"]) == (200, False)
    assert await _revoked(db_session, member_id) == ["member_deactivated"] * 2
    again = await mfa_client.post(f"{path}/deactivate", headers=headers)
    assert again.status_code == 200
    assert kinds(published) == ["account_deactivated"]
    (row,) = await _audited(db_session, "team.member.deactivated")
    assert row.metadata_json["sessions_revoked"] == 2


async def test_only_the_home_organization_deactivates_but_others_can_remove(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    home, other = await seed_org(db_session), await seed_org(db_session)
    admin = await seed_member(db_session, organization=other, role=OrganizationRole.admin)
    member = await seed_member(db_session, organization=home)
    await add_membership(db_session, member, other, OrganizationRole.member)
    await seed_session_row(db_session, member, home.id)
    path, member_id = await _path(db_session, member, other), member.id
    headers = await _signed_in(mfa_client, admin)
    refused = await mfa_client.post(f"{path}/deactivate", headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "foreign_identity"
    assert "You can remove the member" in refused.json()["detail"]["message"]
    assert await _active(db_session, member_id)
    assert await _revoked(db_session, member_id) == [None]
    assert published == []
    assert len(await _audited(db_session, "team.member.deactivated.refused")) == 1

    assert (await mfa_client.delete(path, headers=headers)).status_code == 200
    assert await _active(db_session, member_id)
    assert await _revoked(db_session, member_id) == [None]
    assert kinds(published) == ["member_removed"]


async def test_the_last_owner_who_can_act_stays(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    second = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    owner_path = await _path(db_session, owner, org)
    second_path = await _path(db_session, second, org)
    owner_id = owner.id
    headers = await _signed_in(mfa_client, owner)
    assert (await mfa_client.post(f"{second_path}/deactivate", headers=headers)).status_code == 200
    # Two owners are left on paper, but only one can still act.
    refused = await mfa_client.post(f"{owner_path}/deactivate", headers=headers)
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "Cannot deactivate the last owner",
    )
    removed = await mfa_client.delete(owner_path, headers=headers)
    assert (removed.status_code, removed.json()["detail"]) == (409, "Cannot remove the last owner")
    deleted = await mfa_client.delete(f"{API}/me", headers=headers)
    assert deleted.status_code == 409
    assert await _active(db_session, owner_id)
    assert kinds(published) == ["account_deactivated"]


async def test_the_second_of_two_parallel_deactivations_changes_nothing(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    user = await seed_member(db_session)
    assert user.organization_id is not None
    member = await _membership(db_session, user.id, user.organization_id)
    # This request read the account while it was active; the other one was faster.
    await db_session.execute(
        update(User)
        .where(User.id == user.id)
        .values(is_active=False)
        .execution_options(synchronize_session=False)
    )
    assert user.is_active
    changed = await member_account.deactivate_member(
        db_session, member=member, user=user, actor_user_id=user.id, request_id=None
    )
    assert changed is False and not user.is_active
    assert await _audited(db_session, "team.member.deactivated") == []


# Step-up


@pytest.mark.parametrize("action", ["deactivate", "set-password", "remove"])
async def test_an_enrolled_admin_confirms_the_action(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    action: str,
) -> None:
    org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    member = await seed_member(db_session, organization=org)
    path = await _path(db_session, member, org)
    enrolled = await signed_in_enrolled(mfa_client, db_session, owner)
    headers = bearer(enrolled.access_token)

    async def act(headers: dict[str, str]) -> Response:
        if action == "remove":
            return await mfa_client.delete(path, headers=headers)
        return await mfa_client.post(
            f"{path}/{action}", headers=headers, json={"password": NEW_PASSWORD}
        )

    refused = await act(headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "step_up_required"
    token = await step_up_token(mfa_client, db_session, enrolled)
    assert (await act({**headers, STEP_UP_HEADER: token})).status_code == 200


# Password set by an administrator


async def test_setting_a_password_follows_the_policy_and_ends_sessions(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_password_min_length", 12)
    home, other = await seed_org(db_session), await seed_org(db_session)
    admin = await seed_member(db_session, organization=home, role=OrganizationRole.admin)
    member = await seed_member(db_session, organization=home)
    await add_membership(db_session, member, other, OrganizationRole.member)
    await seed_session_row(db_session, member, other.id)
    path, member_id, email = await _path(db_session, member, home), member.id, member.email
    headers = await _signed_in(mfa_client, admin)
    for password, violation in (("short-1234", "too_short"), (email, "matches_email")):
        refused = await mfa_client.post(
            f"{path}/set-password", headers=headers, json={"password": password}
        )
        assert refused.status_code == 422
        detail = refused.json()["detail"]
        assert detail["code"] == "password_policy_failed"
        assert detail["violations"] == [violation]
    assert await _revoked(db_session, member_id) == [None]
    assert published == []
    assert (await login(mfa_client, member)).status_code == 200

    done = await mfa_client.post(
        f"{path}/set-password", headers=headers, json={"password": NEW_PASSWORD}
    )
    assert done.status_code == 200, done.text
    assert await _revoked(db_session, member_id) == ["password_set_by_admin"] * 2
    assert kinds(published) == ["password_set_by_admin"]
    await db_session.refresh(member)
    assert (await login(mfa_client, member, NEW_PASSWORD)).status_code == 200


# Sign-in


async def test_a_deactivated_account_is_answered_like_a_wrong_password(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    active, inactive = await seed_member(db_session), await seed_member(db_session)
    inactive.is_active = False
    await db_session.commit()
    inactive_id = inactive.id

    async def attempts(user: User, password: str) -> list[tuple[int, Any]]:
        answers = [await login(mfa_client, user, password) for _ in range(6)]
        assert all("set-cookie" not in answer.headers for answer in answers)
        return [(answer.status_code, answer.json()["detail"]) for answer in answers]

    wrong_password = await attempts(active, "not-the-password")
    assert await attempts(inactive, PASSWORD) == wrong_password
    assert [code for code, _ in wrong_password] == [401] * 5 + [423]
    assert await _revoked(db_session, inactive_id) == []
    rows = [
        row for row in await _audited(db_session, "auth.login.failed") if row.user_id == inactive_id
    ]
    assert {row.metadata_json["reason"] for row in rows} == {"user_inactive", "account_locked"}


async def test_no_session_after_deactivation_during_the_second_step(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user = await seed_member(db_session)
    enrolled = await signed_in_enrolled(mfa_client, db_session, user)
    challenge = (await login(mfa_client, user)).json()["challenge_token"]
    user.is_active = False
    await db_session.commit()
    answer = await mfa_client.post(
        f"{API}/auth/mfa/verify",
        json={"challenge_token": challenge, "recovery_code": enrolled.recovery_codes[0]},
    )
    assert answer.status_code == 400
    assert answer.json()["detail"]["code"] == "invalid_or_expired_token"


# Roles that may be given


async def _delegate(db: AsyncSession, org: Organization, *, permissions: tuple[str, ...]) -> User:
    user = await seed_member(db, organization=org, role=OrganizationRole.member)
    role = CustomRole(organization_id=org.id, name=f"Role {uuid4().hex[:6]}")
    role.permissions = [CustomRolePermission(permission=name) for name in permissions]
    db.add(role)
    await db.flush()
    (await _membership(db, user.id, org.id)).custom_role_id = role.id
    await db.commit()
    return user


async def test_a_delegate_gives_only_roles_within_the_own_permissions(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    org = await seed_org(db_session)
    delegate = await _delegate(db_session, org, permissions=("team:manage", "team:view"))
    wider = await _delegate(db_session, org, permissions=("roles:manage",))
    target = await seed_member(db_session, organization=org)
    path, target_id = await _path(db_session, target, org), target.id
    wide_id = str((await _membership(db_session, wider.id, org.id)).custom_role_id)
    own_id = str((await _membership(db_session, delegate.id, org.id)).custom_role_id)
    headers = await _signed_in(mfa_client, delegate)

    refused = [
        await mfa_client.post(
            f"{MEMBERS}/invite", headers=headers, json={"email": "a@example.com", "role": "admin"}
        ),
        await mfa_client.patch(f"{path}/role", headers=headers, json={"role": "admin"}),
        await mfa_client.patch(f"{path}/role", headers=headers, json={"custom_role_id": wide_id}),
    ]
    assert [answer.status_code for answer in refused] == [403] * 3
    assert {answer.json()["detail"]["code"] for answer in refused} == {"role_not_grantable"}
    unchanged = await _membership(db_session, target_id, org.id)
    assert (unchanged.role, unchanged.custom_role_id) == ("member", None)
    assert published == []

    invited = await mfa_client.post(
        f"{MEMBERS}/invite", headers=headers, json={"email": "a@example.com", "role": "viewer"}
    )
    assert invited.status_code == 201, invited.text
    for body in ({"custom_role_id": own_id}, {"role": "viewer"}):
        assert (
            await mfa_client.patch(f"{path}/role", headers=headers, json=body)
        ).status_code == 200


async def _act(client: AsyncClient, path: str, headers: dict[str, str], action: str) -> Response:
    if action == "remove":
        return await client.delete(path, headers=headers)
    if action == "role":
        return await client.patch(f"{path}/role", headers=headers, json={"role": "viewer"})
    return await client.post(f"{path}/{action}", headers=headers, json={"password": NEW_PASSWORD})


ACTIONS = ("role", "set-password", "deactivate", "reactivate", "remove")


@pytest.mark.parametrize("actor_role", ["admin", "delegate"])
async def test_nobody_acts_on_a_member_who_may_do_more(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
    actor_role: str,
) -> None:
    org = await seed_org(db_session)
    # A second owner, so that the last-owner rule is not what refuses.
    await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    out_of_reach = [await seed_member(db_session, organization=org, role=OrganizationRole.owner)]
    if actor_role == "admin":
        actor = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    else:
        actor = await _delegate(db_session, org, permissions=("team:manage",))
        out_of_reach += [
            await seed_member(db_session, organization=org, role=OrganizationRole.admin),
            await seed_member(db_session, organization=org, role=OrganizationRole.billing_admin),
            await _delegate(db_session, org, permissions=("roles:manage",)),
        ]
    targets = [
        (user.id, await _path(db_session, user, org), user.hashed_password) for user in out_of_reach
    ]
    headers = await _signed_in(mfa_client, actor)
    for user_id, path, password_hash in targets:
        for action in ACTIONS:
            refused = await _act(mfa_client, path, headers, action)
            assert refused.status_code == 403, (action, refused.text)
            assert refused.json()["detail"]["code"] == "member_not_manageable"
        assert await _active(db_session, user_id)
        stored = await db_session.scalar(select(User.hashed_password).where(User.id == user_id))
        assert stored == password_hash
    assert published == []


@pytest.mark.parametrize(
    ("actor_role", "target_role"),
    [
        ("owner", "admin"),
        ("admin", "admin"),
        ("admin", "billing_admin"),
        ("admin", "security_admin"),
        ("delegate", "member"),
    ],
)
async def test_members_within_reach_can_be_managed(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    actor_role: str,
    target_role: str,
) -> None:
    org = await seed_org(db_session)
    if actor_role == "delegate":
        actor = await _delegate(db_session, org, permissions=("team:manage",))
    else:
        actor = await seed_member(db_session, organization=org, role=OrganizationRole(actor_role))
    target = await seed_member(db_session, organization=org, role=OrganizationRole(target_role))
    path = await _path(db_session, target, org)
    headers = await _signed_in(mfa_client, actor)
    for action in ("set-password", "deactivate", "reactivate", "role", "remove"):
        done = await _act(mfa_client, path, headers, action)
        assert done.status_code == 200, (action, done.text)


async def test_an_owner_acts_on_another_owner(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    owner = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    second = await seed_member(db_session, organization=org, role=OrganizationRole.owner)
    path = await _path(db_session, second, org)
    headers = await _signed_in(mfa_client, owner)
    for action in ("set-password", "deactivate", "reactivate"):
        assert (await _act(mfa_client, path, headers, action)).status_code == 200
    # Owners are neither removed nor given another role here.
    for action in ("role", "remove"):
        assert (await _act(mfa_client, path, headers, action)).status_code == 409


async def test_admins_give_every_role_but_owner(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    headers = await _signed_in(mfa_client, admin)
    for role, code in (("admin", 201), ("billing_admin", 201), ("owner", 422)):
        answer = await mfa_client.post(
            f"{MEMBERS}/invite",
            headers=headers,
            json={"email": f"{role}@example.com", "role": role},
        )
        assert answer.status_code == code


async def test_a_custom_role_of_another_organization_is_not_found(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, other = await seed_org(db_session), await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    target = await seed_member(db_session, organization=org)
    foreign = CustomRole(organization_id=other.id, name="Theirs", permissions=[])
    db_session.add(foreign)
    await db_session.commit()
    path, target_id, foreign_id = await _path(db_session, target, org), target.id, str(foreign.id)
    answer = await mfa_client.patch(
        f"{path}/role",
        headers=await _signed_in(mfa_client, admin),
        json={"custom_role_id": foreign_id},
    )
    assert (answer.status_code, answer.json()["detail"]) == (404, "Custom role not found")
    assert (await _membership(db_session, target_id, org.id)).custom_role_id is None


# Invitations and the member list


async def test_an_existing_account_keeps_its_name_when_invited(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    person = await seed_member(db_session)
    invited = await mfa_client.post(
        f"{MEMBERS}/invite",
        headers=await _signed_in(mfa_client, admin),
        json={"email": person.email, "role": "viewer", "name": "Another Name"},
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["invited"] is True
    assert invited.json()["member"]["name"] == "MFA User"
    await db_session.refresh(person)
    assert person.display_name == "MFA User"


async def test_an_open_invitation_is_sent_again_only_with_the_same_role(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    org = await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    headers = await _signed_in(mfa_client, admin)

    async def invite(role: str, name: str) -> Response:
        return await mfa_client.post(
            f"{MEMBERS}/invite",
            headers=headers,
            json={"email": "new@example.com", "role": role, "name": name},
        )

    assert (await invite("member", "First Name")).status_code == 201
    again = await invite("member", "Second Name")
    assert (again.status_code, again.json()["invited"]) == (201, False)
    assert again.json()["member"]["name"] == "First Name"
    other_role = await invite("admin", "First Name")
    assert other_role.status_code == 409
    assert other_role.json()["detail"]["code"] == "already_member"
    assert kinds(published) == ["invite", "invite"]


async def test_status_filter_counts_and_pages_like_the_list(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    headers = await _signed_in(mfa_client, admin)
    for index in range(3):
        answer = await mfa_client.post(
            f"{MEMBERS}/invite",
            headers=headers,
            json={"email": f"new{index}@example.com", "role": "member"},
        )
        assert answer.status_code == 201
    gone = await seed_member(db_session, organization=org)
    gone.is_active = False
    invitation = (
        await db_session.execute(
            select(OrganizationInvitation).where(OrganizationInvitation.email == "new0@example.com")
        )
    ).scalar_one()
    invitation.token_hash = hash_invite_token("known-token-" * 4)
    await db_session.commit()

    async def listed(**params: Any) -> tuple[int, int]:
        body = (await mfa_client.get(MEMBERS, headers=headers, params=params)).json()
        if "status" in params:
            assert {item["status"] for item in body["items"]} <= {params["status"]}
        return body["total"], len(body["items"])

    assert await listed() == (5, 5)
    assert await listed(status="disabled", limit=1) == (1, 1)
    assert await listed(status="invited", limit=2) == (3, 2)
    assert await listed(status="invited", limit=2, offset=2) == (3, 1)

    accepted = await mfa_client.post(
        f"{API}/team/invitations/accept",
        json={"token": "known-token-" * 4, "password": NEW_PASSWORD},
    )
    assert accepted.status_code == 200, accepted.text
    assert await listed(status="invited") == (2, 2)
    assert await listed(status="active") == (2, 2)
    assert await listed(status="active", search="new0", role="member") == (1, 1)


async def test_the_status_in_sql_is_the_status_in_python(db_session: AsyncSession) -> None:
    from datetime import UTC, datetime

    from app.domains.team.repositories.team import member_status

    org = await seed_org(db_session)
    for mark in ("invite::", "user-"):
        for active in (True, False):
            for password in (None, "hash"):
                for verified in (None, datetime.now(UTC)):
                    user = User(
                        organization_id=org.id,
                        external_auth_id=f"{mark}{uuid4()}",
                        email=f"{uuid4().hex}@example.com",
                        is_active=active,
                        hashed_password=password,
                        email_verified_at=verified,
                    )
                    db_session.add(user)
                    await db_session.flush()
                    db_session.add(
                        OrganizationMember(organization_id=org.id, user_id=user.id, role="member")
                    )
    await db_session.flush()
    rows = await db_session.execute(
        select(OrganizationMember, User, member_status())
        .join(User, OrganizationMember.user_id == User.id)
        .where(OrganizationMember.organization_id == org.id)
    )
    seen = [
        (in_sql, TeamService.resolve_member_status(OrganizationMember(user=user)))
        for _, user, in_sql in rows.all()
    ]
    assert len(seen) == 16
    assert all(in_sql == in_python for in_sql, in_python in seen)
    assert {in_sql for in_sql, _ in seen} == {"active", "invited", "disabled"}
