"""The SSO MFA exemption holds only in the SSO organisation (1.0.0, B1).

In 0.9.0 any ``auth_method == 'sso'`` session satisfied MFA in every organisation it served,
so a member signed in through organisation A's IdP could switch to organisation B (which
requires MFA past its grace period) without a second factor. The session now records the
organisation whose SSO configuration opened it (``sso_organization_id``), and only that
organisation counts the session as MFA-satisfied. Password sessions are unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Request, Response
from httpx import AsyncClient
from mfa_support import (
    API,
    add_membership,
    bearer,
    login,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
    require_mfa,
    seed_member,
    seed_org,
    seed_session_row,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import principal_snapshot
from app.auth.mfa_policy_check import session_satisfies_mfa, sso_exempts
from app.auth.principal_snapshot import PRINCIPAL_SNAPSHOT_KEY_VERSION, SessionSnapshot
from app.core.config import settings
from app.domains.auth.services import mfa_login
from app.domains.auth.services.session_issuer import issue_session
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.saml_support import seed_sso_config, signed_b64_for_config

pytestmark = [pytest.mark.asyncio]


def _code(response: Any) -> str | None:
    body = response.json()
    for candidate in (body.get("detail"), (body.get("error") or {}).get("details"), body):
        if isinstance(candidate, dict) and isinstance(candidate.get("code"), str):
            return str(candidate["code"])
    return None


async def _rows(db_session: AsyncSession, user: User) -> list[AuthRefreshSession]:
    result = await db_session.execute(
        select(AuthRefreshSession)
        .where(AuthRefreshSession.user_id == user.id)
        .order_by(AuthRefreshSession.created_at)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())


async def _sso_sign_in(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, user: User
) -> tuple[UUID, dict[str, Any]]:
    """Sign ``user`` in through their home organisation's SAML configuration."""
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    org_id = user.organization_id
    config = await seed_sso_config(db_session, org_id)
    response = await client.post(
        f"{API}/auth/sso/{org_id}/callback",
        data={"SAMLResponse": signed_b64_for_config(config, user.email)},
        headers={"accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return org_id, body


async def test_sso_callback_records_the_sso_organisation_and_satisfies_its_policy(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org, password=None)
    org_id, body = await _sso_sign_in(mfa_client, db_session, monkeypatch, user)
    rows = await _rows(db_session, user)
    assert [(row.auth_method, row.sso_organization_id) for row in rows] == [("sso", org_id)]

    await require_mfa(db_session, org_id)
    ok = await mfa_client.get(
        f"{API}/auth/effective-permissions", headers=bearer(body["access_token"])
    )
    assert ok.status_code == 200, ok.text
    refreshed = await mfa_client.post(f"{API}/auth/token/refresh")
    assert refreshed.status_code == 200, refreshed.text
    # Rotation keeps the SSO organisation on the new row (server state, not the request).
    latest = (await _rows(db_session, user))[-1]
    assert latest.auth_method == "sso" and latest.sso_organization_id == org_id


async def test_sso_session_switching_to_another_mfa_organisation_is_blocked(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = await seed_org(db_session)
    strict = await seed_org(db_session)
    user = await seed_member(db_session, organization=home, password=None)
    await add_membership(db_session, user, strict, OrganizationRole.member)
    _, body = await _sso_sign_in(mfa_client, db_session, monkeypatch, user)
    await require_mfa(db_session, strict.id)
    token = body["access_token"]

    home_ok = await mfa_client.get(f"{API}/auth/effective-permissions", headers=bearer(token))
    assert home_ok.status_code == 200
    switched = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(token, **{"x-organization-id": str(strict.id)}),
    )
    assert switched.status_code == 403
    assert _code(switched) == "mfa_enrolment_required"
    # The MFA and session routes stay reachable in the strict organisation.
    session_route = await mfa_client.get(
        f"{API}/auth/session", headers=bearer(token, **{"x-organization-id": str(strict.id)})
    )
    assert session_route.status_code == 200


async def test_sso_session_inside_the_grace_period_is_not_blocked(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    home = await seed_org(db_session)
    strict = await seed_org(db_session)
    user = await seed_member(db_session, organization=home, password=None)
    await add_membership(db_session, user, strict, OrganizationRole.member)
    access, _ = await seed_session_row(db_session, user, home.id, auth_method="sso")
    await require_mfa(db_session, strict.id, since=datetime.now(UTC), grace_days=7)
    switched = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(access, **{"x-organization-id": str(strict.id)}),
    )
    assert switched.status_code == 200


async def test_password_sessions_are_unchanged(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    home = await seed_org(db_session)
    strict = await seed_org(db_session)
    user = await seed_member(db_session, organization=home)
    await add_membership(db_session, user, strict, OrganizationRole.member)
    await require_mfa(db_session, strict.id)
    token = (await login(mfa_client, user)).json()["access_token"]
    switched = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(token, **{"x-organization-id": str(strict.id)}),
    )
    assert switched.status_code == 403
    assert _code(switched) == "mfa_enrolment_required"
    # A password session that passed MFA is accepted in every organisation.
    verified, _ = await seed_session_row(
        db_session, user, home.id, mfa_verified_at=datetime.now(UTC)
    )
    accepted = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(verified, **{"x-organization-id": str(strict.id)}),
    )
    assert accepted.status_code == 200
    rows = await _rows(db_session, user)
    assert all(row.sso_organization_id is None for row in rows)


async def test_refresh_check_counts_the_sso_organisation_only(db_session: AsyncSession) -> None:
    home = await seed_org(db_session)
    strict = await seed_org(db_session)
    user = await seed_member(db_session, organization=home, password=None)
    await require_mfa(db_session, strict.id)
    session_row = AuthRefreshSession(
        organization_id=strict.id,
        user_id=user.id,
        session_id=uuid4(),
        refresh_token_hash=uuid4().hex,
        refresh_token_jti=uuid4().hex,
        expires_at=datetime.now(UTC),
        auth_method="sso",
        sso_organization_id=home.id,
    )
    with pytest.raises(HTTPException) as refused:
        await mfa_login.check_refresh(
            db_session, session_record=session_row, user=user, organization_id=strict.id
        )
    assert refused.value.status_code == 403
    assert refused.value.detail["code"] == "mfa_enrolment_required"
    session_row.sso_organization_id = strict.id
    await mfa_login.check_refresh(
        db_session, session_record=session_row, user=user, organization_id=strict.id
    )


def test_exemption_rule() -> None:
    org_a, org_b = uuid4(), uuid4()
    assert sso_exempts("sso", org_a, org_a)
    assert sso_exempts("sso", org_a, str(org_a))
    assert not sso_exempts("sso", org_a, org_b)
    # A session without a recorded SSO organisation (not backfilled) is not exempt.
    assert not sso_exempts("sso", None, org_a)
    assert not sso_exempts("password", org_a, org_a)
    snapshot = SessionSnapshot(present=True, auth_method="sso", sso_organization_id=org_a)
    assert session_satisfies_mfa(snapshot, str(org_a))
    assert not session_satisfies_mfa(snapshot, str(org_b))
    verified = SessionSnapshot(present=True, mfa_verified_at=datetime.now(UTC))
    assert session_satisfies_mfa(verified, str(org_b))


def test_snapshot_carries_the_sso_organisation_under_a_new_key_version() -> None:
    assert PRINCIPAL_SNAPSHOT_KEY_VERSION == "v3"
    org_id = uuid4()
    user = User(id=uuid4(), organization_id=org_id, email="s@example.com", is_active=True)
    user.memberships = []
    row = AuthRefreshSession(
        user_id=user.id,
        expires_at=datetime.now(UTC),
        auth_method="sso",
        sso_organization_id=org_id,
    )
    snapshot = principal_snapshot.build_snapshot(user, row)
    assert snapshot.session.sso_organization_id == org_id
    dumped = principal_snapshot.PRINCIPAL_SNAPSHOT_ADAPTER.dump_python(snapshot, mode="json")
    assert dumped["session"]["sso_organization_id"] == str(org_id)


async def test_issue_session_requires_the_sso_organisation_exactly_for_sso(
    db_session: AsyncSession,
) -> None:
    org = await seed_org(db_session)
    user = await seed_member(db_session, organization=org)
    membership = (
        await db_session.execute(
            select(OrganizationMember).where(OrganizationMember.user_id == user.id)
        )
    ).scalar_one()
    request = Request({"type": "http", "headers": [], "client": ("203.0.113.1", 1)})
    for auth_method, sso_org in (("sso", None), ("password", org.id)):
        with pytest.raises(ValueError, match="sso_organization_id"):
            await issue_session(
                db_session,
                request=request,
                response=Response(),
                user=user,
                membership=membership,
                auth_method=auth_method,  # type: ignore[arg-type]
                sso_organization_id=sso_org,
            )


async def test_sso_row_without_the_sso_organisation_keeps_its_own_organisation_only(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    """A row written by a 0.9.0 process during a rolling deploy has no ``sso_organization_id``.

    The 0.9.0 code still serves SSO callbacks and refreshes after the migration's data step,
    and its rotation writes the new row without the column. Such a session keeps the
    exemption in its own organisation (where the SSO callback opened it and which refresh
    never changes) and nowhere else.
    """
    home = await seed_org(db_session)
    strict = await seed_org(db_session)
    user = await seed_member(db_session, organization=home, password=None)
    await add_membership(db_session, user, strict, OrganizationRole.member)
    access, _ = await seed_session_row(db_session, user, home.id, auth_method="sso")
    for row in await _rows(db_session, user):
        row.sso_organization_id = None
    await db_session.commit()
    await require_mfa(db_session, home.id)
    await require_mfa(db_session, strict.id)

    at_home = await mfa_client.get(f"{API}/auth/effective-permissions", headers=bearer(access))
    assert at_home.status_code == 200, at_home.text
    switched = await mfa_client.get(
        f"{API}/auth/effective-permissions",
        headers=bearer(access, **{"x-organization-id": str(strict.id)}),
    )
    assert switched.status_code == 403
    assert _code(switched) == "mfa_enrolment_required"


async def test_refresh_check_falls_back_to_the_session_organisation(
    db_session: AsyncSession,
) -> None:
    home = await seed_org(db_session)
    strict = await seed_org(db_session)
    user = await seed_member(db_session, organization=home, password=None)
    await require_mfa(db_session, home.id)
    await require_mfa(db_session, strict.id)
    legacy_row = AuthRefreshSession(
        organization_id=home.id,
        user_id=user.id,
        session_id=uuid4(),
        refresh_token_hash=uuid4().hex,
        refresh_token_jti=uuid4().hex,
        expires_at=datetime.now(UTC),
        auth_method="sso",
        sso_organization_id=None,
    )
    await mfa_login.check_refresh(
        db_session, session_record=legacy_row, user=user, organization_id=home.id
    )
    with pytest.raises(HTTPException) as refused:
        await mfa_login.check_refresh(
            db_session, session_record=legacy_row, user=user, organization_id=strict.id
        )
    assert refused.value.detail["code"] == "mfa_enrolment_required"


async def test_exemption_fallback_rule() -> None:
    org_a, org_b = uuid4(), uuid4()
    assert sso_exempts("sso", None, org_a, session_organization_id=org_a)
    assert not sso_exempts("sso", None, org_b, session_organization_id=org_a)
    # A recorded SSO organisation wins over the session organisation.
    assert not sso_exempts("sso", org_b, org_a, session_organization_id=org_a)
    assert not sso_exempts("password", None, org_a, session_organization_id=org_a)
    legacy = SessionSnapshot(present=True, auth_method="sso", organization_id=org_a)
    assert session_satisfies_mfa(legacy, str(org_a))
    assert not session_satisfies_mfa(legacy, str(org_b))
