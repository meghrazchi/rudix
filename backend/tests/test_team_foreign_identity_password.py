"""Admin password set for identities owned by another organisation (1.0.0, B2 review, B2-13).

A Rudix identity is global and ``users.organization_id`` is its home organisation (see
``app.auth.sso_session_scope``). An administrator of organisation B can add an existing user of
organisation A to B. Setting that user's password from B used to replace the global password, so
B's administrator could then sign in as the user and act in organisation A. With
``TEAM_RESTRICT_FOREIGN_IDENTITY_PASSWORD_SET`` (default true) only the home organisation may
set the password; ``false`` keeps the 0.9.0 behaviour.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient
from mfa_support import (
    API,
    PASSWORD,
    bearer,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    seed_member,
    seed_org,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import verify_password
from app.core.config import settings
from app.core.metrics import registry
from app.interfaces.http.team import _password_hasher
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.usage import AuditLog
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]

ATTACKER_PASSWORD = "chosen-by-other-org-1"


def _refusals() -> float:
    value = registry.get_sample_value(
        "rudix_team_foreign_identity_refusals_total", {"action": "set_password"}
    )
    return float(value or 0.0)


async def _admin_of_other_org_adds(
    client: AsyncClient, db_session: AsyncSession
) -> tuple[Organization, Organization, User, str, str]:
    """Owner ``victim`` of ``home``; ``attacker`` admin of ``other`` adds the victim to ``other``."""
    home = await seed_org(db_session, name="Home")
    other = await seed_org(db_session, name="Other")
    victim = await seed_member(db_session, organization=home, role=OrganizationRole.owner)
    attacker = await seed_member(db_session, organization=other, role=OrganizationRole.admin)
    signed_in = await login(client, attacker)
    assert signed_in.status_code == 200, signed_in.text
    token = signed_in.json()["access_token"]
    invited = await client.post(
        f"{API}/team/members/invite",
        json={"email": victim.email, "role": "member"},
        headers=bearer(token, **{"X-Organization-ID": str(other.id)}),
    )
    assert invited.status_code == 201, invited.text
    member_id = invited.json()["member"]["member_id"]
    return home, other, victim, token, member_id


async def _set_password(client: AsyncClient, token: str, org: Organization, member_id: str) -> Any:
    return await client.post(
        f"{API}/team/members/{member_id}/set-password",
        json={"password": ATTACKER_PASSWORD},
        headers=bearer(token, **{"X-Organization-ID": str(org.id)}),
    )


async def _stored_hash(db_session: AsyncSession, user_id: UUID) -> str | None:
    row = await db_session.execute(
        select(User.hashed_password)
        .where(User.id == user_id)
        .execution_options(populate_existing=True)
    )
    return row.scalar_one()


async def test_other_organisation_cannot_set_a_foreign_identity_password(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    home, other, victim, token, member_id = await _admin_of_other_org_adds(mfa_client, db_session)
    victim_id, other_id = victim.id, other.id
    assert home.id != other_id
    before = _refusals()

    response = await _set_password(mfa_client, token, other, member_id)

    assert response.status_code == 403, response.text
    assert response.json()["detail"]["code"] == "foreign_identity"
    assert _refusals() == before + 1
    stored = await _stored_hash(db_session, victim_id)
    assert stored is not None and verify_password(PASSWORD, stored, _password_hasher)
    assert (await login(mfa_client, victim, ATTACKER_PASSWORD)).status_code == 401
    assert (await login(mfa_client, victim)).status_code == 200
    audit = (
        await db_session.execute(
            select(AuditLog).where(
                AuditLog.organization_id == other_id,
                AuditLog.action == "team.member.password_set.refused",
            )
        )
    ).scalar_one()
    assert audit.metadata_json["reason"] == "foreign_identity"


async def test_home_organisation_can_still_set_the_password(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    home = await seed_org(db_session, name="Home")
    admin = await seed_member(db_session, organization=home, role=OrganizationRole.admin)
    member = await seed_member(db_session, organization=home)
    signed_in = await login(mfa_client, admin)
    token = signed_in.json()["access_token"]
    listed = await mfa_client.get(
        f"{API}/team/members",
        headers=bearer(token, **{"X-Organization-ID": str(home.id)}),
        params={"limit": 50},
    )
    member_id = next(i["member_id"] for i in listed.json()["items"] if i["email"] == member.email)

    response = await _set_password(mfa_client, token, home, member_id)

    assert response.status_code == 200, response.text
    assert (await login(mfa_client, member, ATTACKER_PASSWORD)).status_code == 200


async def test_off_switch_keeps_the_0_9_0_behaviour(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "team_restrict_foreign_identity_password_set", False)
    _, other, victim, token, member_id = await _admin_of_other_org_adds(mfa_client, db_session)

    response = await _set_password(mfa_client, token, other, member_id)

    assert response.status_code == 200, response.text
    assert (await login(mfa_client, victim, ATTACKER_PASSWORD)).status_code == 200


async def test_foreign_identity_rule() -> None:
    from uuid import uuid4

    from app.auth.foreign_identity import is_foreign_identity

    home, other = uuid4(), uuid4()
    assert is_foreign_identity(User(organization_id=home), other)
    assert not is_foreign_identity(User(organization_id=home), home)
    assert is_foreign_identity(User(organization_id=None), home)
