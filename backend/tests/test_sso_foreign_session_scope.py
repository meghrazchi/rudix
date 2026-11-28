"""SSO sessions for identities owned by another organisation (1.0.0, B2, finding B2-01).

Organisation A's identity provider can sign in a member of A whose identity belongs to
organisation B (an invited member). That session must serve only organisation A and must not
change the identity itself; sessions opened by the identity's own organisation, and password
sessions, are unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime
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
    seed_session_row,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal_snapshot import MembershipSnapshot, PrincipalSnapshot, SessionSnapshot
from app.auth.sso_session_scope import (
    SSO_SESSION_SCOPE,
    is_foreign_identity_session,
    sso_organization_of,
)
from app.core.config import settings
from app.core.metrics import registry
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.user import User
from tests.saml_support import seed_sso_config, signed_b64_for_config

pytestmark = [pytest.mark.asyncio]


def _code(response: Any) -> str | None:
    body = response.json()
    for candidate in (body.get("detail"), (body.get("error") or {}).get("details"), body):
        if isinstance(candidate, dict) and isinstance(candidate.get("code"), str):
            return str(candidate["code"])
    return None


def _refusals(surface: str) -> float:
    value = registry.get_sample_value(
        "rudix_auth_sso_session_scope_refusals_total", {"surface": surface}
    )
    return float(value or 0.0)


async def _foreign_member(db_session: AsyncSession) -> tuple[Organization, Organization, User]:
    """A user owned by ``home`` who is also a member of ``sso_org``."""
    home = await seed_org(db_session, name="Home")
    sso_org = await seed_org(db_session, name="SSO")
    user = await seed_member(db_session, organization=home, password=None)
    await add_membership(db_session, user, sso_org, OrganizationRole.member)
    return home, sso_org, user


async def _sso_token(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    org: Any,
    user: User,
) -> str:
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(settings, "metrics_enabled", True)
    config = await seed_sso_config(db_session, org.id)
    response = await client.post(
        f"{API}/auth/sso/{org.id}/callback",
        data={"SAMLResponse": signed_b64_for_config(config, user.email)},
        headers={"accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["access_token"])


async def test_foreign_sso_session_serves_only_its_organisation(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, sso_org, user = await _foreign_member(db_session)
    token = await _sso_token(mfa_client, db_session, monkeypatch, sso_org, user)
    before = _refusals("organization")

    own = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(token, **{"x-organization-id": str(sso_org.id)}),
    )
    assert own.status_code == 200, own.text
    other = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(token, **{"x-organization-id": str(home.id)}),
    )
    assert other.status_code == 403
    assert _code(other) == SSO_SESSION_SCOPE
    assert _refusals("organization") == before + 1


async def test_foreign_sso_session_cannot_change_the_identity(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, sso_org, user = await _foreign_member(db_session)
    token = await _sso_token(mfa_client, db_session, monkeypatch, sso_org, user)
    before = _refusals("identity")
    headers = bearer(token)

    enroll = await mfa_client.post(f"{API}/auth/mfa/totp/enroll", json={}, headers=headers)
    confirm = await mfa_client.post(
        f"{API}/auth/mfa/totp/confirm", json={"code": "000000"}, headers=headers
    )
    regenerate = await mfa_client.post(f"{API}/auth/mfa/recovery-codes/regenerate", headers=headers)
    disable = await mfa_client.delete(f"{API}/auth/mfa/totp", headers=headers)
    delete = await mfa_client.delete(f"{API}/me", headers=headers)

    for response in (enroll, confirm, regenerate, disable, delete):
        assert response.status_code == 403, response.text
        assert _code(response) == SSO_SESSION_SCOPE
    assert _refusals("identity") == before + 5
    still_there = (
        await db_session.execute(select(User).where(User.id == user.id))
    ).scalar_one_or_none()
    assert still_there is not None


async def test_home_organisation_sso_session_is_unchanged(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home, other, user = await _foreign_member(db_session)
    token = await _sso_token(mfa_client, db_session, monkeypatch, home, user)
    switched = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(token, **{"x-organization-id": str(other.id)}),
    )
    assert switched.status_code == 200, switched.text
    status_route = await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(token))
    assert status_route.status_code == 200


async def test_password_sessions_and_the_off_switch_keep_0_9_0_behaviour(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = await seed_org(db_session)
    other = await seed_org(db_session)
    user = await seed_member(db_session, organization=home)
    await add_membership(db_session, user, other, OrganizationRole.member)
    password_token = (await login(mfa_client, user)).json()["access_token"]
    switched = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(password_token, **{"x-organization-id": str(other.id)}),
    )
    assert switched.status_code == 200

    foreign, _ = await seed_session_row(db_session, user, other.id, auth_method="sso")
    refused = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(foreign, **{"x-organization-id": str(home.id)}),
    )
    assert refused.status_code == 403
    monkeypatch.setattr(settings, "sso_restrict_foreign_identity_sessions", False)
    allowed = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(foreign, **{"x-organization-id": str(home.id)}),
    )
    assert allowed.status_code == 200
    status_route = await mfa_client.get(f"{API}/auth/mfa/status", headers=bearer(foreign))
    assert status_route.status_code == 200


def _snapshot(*, auth_method: str, sso_org: Any, session_org: Any, home: Any) -> PrincipalSnapshot:
    return PrincipalSnapshot(
        user_id=uuid4(),
        is_active=True,
        default_organization_id=home,
        memberships={str(session_org): MembershipSnapshot(role="member")},
        session=SessionSnapshot(
            present=True,
            auth_method=auth_method,
            sso_organization_id=sso_org,
            organization_id=session_org,
            expires_at=datetime.now(UTC),
        ),
    )


def test_scope_rule() -> None:
    home, other = uuid4(), uuid4()
    password = _snapshot(auth_method="password", sso_org=None, session_org=other, home=home)
    assert sso_organization_of(password.session) is None
    assert not is_foreign_identity_session(password)
    own = _snapshot(auth_method="sso", sso_org=home, session_org=home, home=home)
    assert not is_foreign_identity_session(own)
    foreign = _snapshot(auth_method="sso", sso_org=other, session_org=other, home=home)
    assert is_foreign_identity_session(foreign)
    # A 0.9.0 row without the SSO organisation falls back to the session's organisation.
    legacy = _snapshot(auth_method="sso", sso_org=None, session_org=other, home=home)
    assert sso_organization_of(legacy.session) == other
    assert is_foreign_identity_session(legacy)
    homeless = _snapshot(auth_method="sso", sso_org=other, session_org=other, home=None)
    assert is_foreign_identity_session(homeless)
