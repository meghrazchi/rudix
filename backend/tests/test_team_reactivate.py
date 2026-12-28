"""Activate a deactivated member again: who may, what changes, and who is told."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    add_membership,
    bearer,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_member,
    seed_org,
    signed_in_enrolled,
    step_up_token,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.step_up import STEP_UP_HEADER
from app.core.config import settings
from app.core.metrics_auth import TEAM_FOREIGN_IDENTITY_REFUSALS_TOTAL
from app.domains.quota.services import quota_service
from app.domains.team.services import reactivation
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User
from tests.account_email_support import kinds, published  # noqa: F401 - fixture

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]


async def _member_id(db: AsyncSession, user_id: Any, org_id: Any) -> str:
    row = await db.execute(
        select(OrganizationMember.id).where(
            OrganizationMember.user_id == user_id, OrganizationMember.organization_id == org_id
        )
    )
    return str(row.scalar_one())


async def _audit(db: AsyncSession, action: str) -> list[AuditLog]:
    return list((await db.execute(select(AuditLog).where(AuditLog.action == action))).scalars())


async def _is_active(db: AsyncSession, user_id: Any) -> bool:
    row = await db.execute(select(User.is_active).where(User.id == user_id))
    return bool(row.scalar_one())


@pytest.fixture
async def team(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> AsyncIterator[dict[str, Any]]:
    org = await seed_org(db_session)
    admin = await seed_member(db_session, organization=org, role=OrganizationRole.admin)
    member = await seed_member(db_session, organization=org)
    token = (await login(mfa_client, admin)).json()["access_token"]
    yield {
        "org": org.id,
        "admin": admin.id,
        "member": member.id,
        "path": f"{API}/team/members/{await _member_id(db_session, member.id, org.id)}",
        "headers": bearer(token),
    }


async def test_deactivate_and_reactivate(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    team: dict[str, Any],
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    path, headers = team["path"], team["headers"]
    for _ in range(2):
        off = await mfa_client.post(f"{path}/deactivate", headers=headers)
        assert off.status_code == 200
        assert (off.json()["status"], off.json()["is_active"]) == ("disabled", False)
    assert kinds(published) == ["account_deactivated"]
    listed = await mfa_client.get(f"{API}/team/members?status=disabled", headers=headers)
    assert [item["user_id"] for item in listed.json()["items"]] == [str(team["member"])]

    for _ in range(2):
        on = await mfa_client.post(f"{path}/reactivate", headers=headers)
        assert on.status_code == 200, on.text
        assert (on.json()["status"], on.json()["is_active"]) == ("active", True)
    assert await _is_active(db_session, team["member"])
    # The second call changed nothing: no audit row and no email.
    assert kinds(published) == ["account_deactivated", "account_reactivated"]
    assert published[1]["user_id"] == str(team["member"])
    assert published[1]["details"] == {"actor_id": str(team["admin"])}
    audit = await _audit(db_session, "team.member.reactivated")
    assert [row.user_id for row in audit] == [team["admin"]]


async def test_only_the_home_organization_may_reactivate(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    team: dict[str, Any],
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The switch for passwords does not open this one.
    monkeypatch.setattr(settings, "team_restrict_foreign_identity_password_set", False)
    monkeypatch.setattr(settings, "metrics_enabled", True)
    counter = TEAM_FOREIGN_IDENTITY_REFUSALS_TOTAL.labels(action="reactivate")
    before = counter._value.get()
    foreigner = await seed_member(db_session)
    foreigner.is_active = False
    foreigner_id = foreigner.id
    organization = await db_session.get(Organization, team["org"])
    assert organization is not None
    await add_membership(db_session, foreigner, organization, OrganizationRole.member)
    target = await _member_id(db_session, foreigner_id, team["org"])
    refused = await mfa_client.post(
        f"{API}/team/members/{target}/reactivate", headers=team["headers"]
    )
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "foreign_identity"
    assert not await _is_active(db_session, foreigner_id)
    assert published == []
    assert len(await _audit(db_session, "team.member.reactivated.refused")) == 1
    assert counter._value.get() == before + 1


async def test_unknown_and_foreign_members_are_not_found(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    team: dict[str, Any],
) -> None:
    stranger = await seed_member(db_session)
    stranger_member = await _member_id(db_session, stranger.id, stranger.organization_id)
    for member_id in (stranger_member, str(uuid4()), "not-a-uuid"):
        response = await mfa_client.post(
            f"{API}/team/members/{member_id}/reactivate", headers=team["headers"]
        )
        assert response.status_code == 404


async def test_a_member_may_not_reactivate(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    team: dict[str, Any],
) -> None:
    organization = await db_session.get(Organization, team["org"])
    plain = await seed_member(db_session, organization=organization)
    token = (await login(mfa_client, plain)).json()["access_token"]
    response = await mfa_client.post(f"{team['path']}/reactivate", headers=bearer(token))
    assert response.status_code == 403


async def test_enrolled_admin_needs_step_up(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    team: dict[str, Any],
) -> None:
    organization = await db_session.get(Organization, team["org"])
    owner = await seed_member(db_session, organization=organization, role=OrganizationRole.owner)
    enrolled = await signed_in_enrolled(mfa_client, db_session, owner)
    headers = bearer(enrolled.access_token)
    refused = await mfa_client.post(f"{team['path']}/reactivate", headers=headers)
    assert refused.status_code == 403
    token = await step_up_token(mfa_client, db_session, enrolled)
    allowed = await mfa_client.post(
        f"{team['path']}/reactivate", headers={**headers, STEP_UP_HEADER: token}
    )
    assert allowed.status_code == 200


async def test_an_organization_over_its_seat_limit_is_refused(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    team: dict[str, Any],
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member = await db_session.get(User, team["member"])
    assert member is not None
    member.is_active = False
    await db_session.commit()
    limit = 2
    asked: list[dict[str, Any]] = []

    async def check(_: AsyncSession, **kwargs: Any) -> quota_service.QuotaCheckResult:
        asked.append(kwargs)
        used = kwargs["current_value_override"] + kwargs["requested_amount"]
        return quota_service.QuotaCheckResult.model_construct(
            allowed=used <= limit,
            current_value=kwargs["current_value_override"],
            effective_hard_limit=limit,
            effective_soft_limit=None,
            reset_window="none",
            next_reset_at=None,
        )

    monkeypatch.setattr("app.domains.quota.services.plan_enforcement_service.check_quota", check)
    limit = 1
    full = await mfa_client.post(f"{team['path']}/reactivate", headers=team["headers"])
    assert full.status_code == 403
    assert full.json()["detail"]["code"] == "plan_limit_exceeded"
    assert not await _is_active(db_session, team["member"])
    assert published == []
    # A deactivated member still has the seat, so an organization at its limit may do it.
    limit = 2
    fits = await mfa_client.post(f"{team['path']}/reactivate", headers=team["headers"])
    assert fits.status_code == 200
    assert {call["requested_amount"] for call in asked} == {0}


async def test_the_second_of_two_parallel_requests_changes_nothing(
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await seed_member(db_session)
    member = (
        await db_session.execute(
            select(OrganizationMember).where(OrganizationMember.user_id == user.id)
        )
    ).scalar_one()
    # This request read the account while it was inactive; the other one has committed since.
    stale = User(id=user.id, organization_id=user.organization_id, is_active=False)
    changed = await reactivation.reactivate_member(
        db_session, member=member, user=stale, actor_user_id=user.id, request_id=None
    )
    assert changed is False
    assert await _audit(db_session, "team.member.reactivated") == []
