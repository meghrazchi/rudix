"""Fixtures and helpers for the MFA, step-up, and session tests (0.9.0, A2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.auth.passwords import hash_password
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.db.tenant_context import bind_session_tenant
from app.domains.auth.services import totp
from app.interfaces.http.auth_common import _password_hasher
from app.main import app
from app.models.enums import OrganizationRole
from app.models.mfa import UserMfaFactor
from app.models.org_login_policy import OrgLoginPolicy
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

PASSWORD = "mfa-test-password-1"
API = "/api/v1"


@pytest_asyncio.fixture
async def mfa_client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", False)
    # Five usable steps per 30 s, so a test can sign in and step up within one step.
    monkeypatch.setattr(settings, "auth_mfa_totp_window_steps", 2)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncIterator[AsyncSession]:
        # Real requests get a fresh session; this shared one must not carry the previous
        # request's tenant binding into the next request.
        db_session.info.pop("enforce_tenant_guard", None)
        bind_session_tenant(db_session, None)
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def seed_org(db_session: AsyncSession, *, name: str = "MFA Org") -> Organization:
    suffix = uuid4().hex[:8]
    organization = Organization(name=f"{name} {suffix}", slug=f"mfa-{suffix}")
    db_session.add(organization)
    await db_session.flush()
    return organization


async def seed_member(
    db_session: AsyncSession,
    *,
    organization: Organization | None = None,
    role: OrganizationRole = OrganizationRole.member,
    password: str | None = PASSWORD,
) -> User:
    org = organization or await seed_org(db_session)
    user = User(
        organization_id=org.id,
        external_auth_id=f"mfa-{uuid4().hex[:8]}",
        email=f"mfa-{uuid4().hex[:8]}@example.com",
        display_name="MFA User",
        hashed_password=hash_password(password, _password_hasher) if password else None,
        password_state="active" if password else "unset",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db_session.commit()
    return user


async def add_membership(
    db_session: AsyncSession, user: User, organization: Organization, role: OrganizationRole
) -> None:
    db_session.add(
        OrganizationMember(organization_id=organization.id, user_id=user.id, role=role.value)
    )
    await db_session.commit()


async def require_mfa(
    db_session: AsyncSession,
    organization_id: UUID,
    *,
    since: datetime | None = None,
    grace_days: int = 0,
) -> None:
    policy = (
        await db_session.execute(
            select(OrgLoginPolicy).where(OrgLoginPolicy.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if policy is None:
        policy = OrgLoginPolicy(organization_id=organization_id)
        db_session.add(policy)
    policy.mfa_required = True
    policy.mfa_grace_period_days = grace_days
    policy.mfa_required_since = since or (datetime.now(UTC) - timedelta(days=grace_days + 1))
    await db_session.commit()


async def seed_api_key(
    db_session: AsyncSession, organization_id: UUID, user: User, scopes: list[str]
) -> str:
    from app.domains.api_keys.services.api_keys_service import ApiKeysService
    from app.models.api_key import ApiKey

    raw = ApiKeysService.generate_raw_key()
    db_session.add(
        ApiKey(
            organization_id=organization_id,
            name="mfa-test",
            key_prefix=ApiKeysService.key_prefix(raw),
            key_hash=ApiKeysService.hash_key(raw),
            scopes=scopes,
            created_by_id=user.id,
        )
    )
    await db_session.commit()
    return raw


async def seed_session_row(
    db_session: AsyncSession,
    user: User,
    organization_id: UUID,
    *,
    auth_method: str = "password",
    mfa_verified_at: datetime | None = None,
    sso_organization_id: UUID | None = None,
) -> tuple[str, str]:
    """A session opened outside login (legacy or SSO); returns (access, refresh) tokens.

    An SSO session records its SSO organisation (1.0.0): ``organization_id`` unless given.
    """
    if auth_method == "sso" and sso_organization_id is None:
        sso_organization_id = organization_id
    from app.auth.session_repository import AuthSessionRepository
    from app.auth.token_codec import (
        create_app_access_token,
        create_app_refresh_token,
        decode_app_refresh_token,
    )
    from app.domains.auth.services.session_issuer import hash_refresh_token

    session_id = str(uuid4())
    claims = {"subject": str(user.id), "session_id": session_id}
    refresh = create_app_refresh_token(
        **claims, organization_id=str(organization_id), email=user.email
    )
    access = create_app_access_token(
        **claims, organization_id=str(organization_id), email=user.email
    )
    await AuthSessionRepository().create_session(
        db_session,
        organization_id=organization_id,
        user_id=user.id,
        session_id=UUID(session_id),
        refresh_token_hash=hash_refresh_token(refresh),
        refresh_token_jti=str(decode_app_refresh_token(refresh)["jti"]),
        device_name=None,
        user_agent="pytest Chrome on Linux",
        ip_address="203.0.113.9",
        expires_at=datetime.now(UTC) + timedelta(days=1),
        auth_method=auth_method,
        mfa_verified_at=mfa_verified_at,
        sso_organization_id=sso_organization_id,
    )
    await db_session.commit()
    return access, refresh


async def login(client: AsyncClient, user: User, password: str = PASSWORD) -> Response:
    return await client.post(f"{API}/auth/login", json={"email": user.email, "password": password})


def bearer(token: str, **extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", **extra}


async def _last_used_step(db_session: AsyncSession, user_id: UUID) -> int | None:
    factor = (
        await db_session.execute(
            select(UserMfaFactor)
            .where(UserMfaFactor.user_id == user_id)
            .order_by(UserMfaFactor.created_at.desc())
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    return factor.last_used_step if factor is not None else None


async def fresh_code(db_session: AsyncSession, user_id: UUID, secret: str) -> str:
    """A code for the earliest step in the window that is newer than the last used one."""
    current = totp.time_step(datetime.now(UTC))
    last = await _last_used_step(db_session, user_id)
    step = current - 1 if last is None else max(last + 1, current - 1)
    assert step <= current + settings.auth_mfa_totp_window_steps, "TOTP window exhausted"
    return totp.code_at(secret, step)


def wrong_code(secret: str) -> str:
    current = totp.time_step(datetime.now(UTC))
    valid = {totp.code_at(secret, current + offset) for offset in range(-3, 4)}
    candidate = 0
    while f"{candidate:06d}" in valid:
        candidate += 1
    return f"{candidate:06d}"


@dataclass
class Enrolled:
    user: User
    secret: str
    access_token: str
    recovery_codes: list[str]


async def enrol(
    client: AsyncClient, db_session: AsyncSession, user: User, access_token: str
) -> Enrolled:
    started = await client.post(
        f"{API}/auth/mfa/totp/enroll", headers=bearer(access_token), json={"password": PASSWORD}
    )
    assert started.status_code == 200, started.text
    secret = started.json()["secret"]
    code = await fresh_code(db_session, user.id, secret)
    confirmed = await client.post(
        f"{API}/auth/mfa/totp/confirm", headers=bearer(access_token), json={"code": code}
    )
    assert confirmed.status_code == 200, confirmed.text
    return Enrolled(
        user=user,
        secret=secret,
        access_token=access_token,
        recovery_codes=confirmed.json()["recovery_codes"],
    )


async def login_enrolled(
    client: AsyncClient, db_session: AsyncSession, enrolled: Enrolled
) -> dict[str, Any]:
    """Password plus TOTP; returns the session body."""
    challenge = await login(client, enrolled.user)
    assert challenge.status_code == 200, challenge.text
    assert challenge.json()["mfa_required"] is True
    code = await fresh_code(db_session, enrolled.user.id, enrolled.secret)
    verified = await client.post(
        f"{API}/auth/mfa/verify",
        json={"challenge_token": challenge.json()["challenge_token"], "code": code},
    )
    assert verified.status_code == 200, verified.text
    body: dict[str, Any] = verified.json()
    return body


async def signed_in_enrolled(client: AsyncClient, db_session: AsyncSession, user: User) -> Enrolled:
    first = await login(client, user)
    assert first.status_code == 200, first.text
    return await enrol(client, db_session, user, first.json()["access_token"])


async def step_up_token(
    client: AsyncClient,
    db_session: AsyncSession,
    enrolled: Enrolled,
    *,
    recovery_code: str | None = None,
) -> str:
    if recovery_code is not None:
        payload = {"recovery_code": recovery_code}
    else:
        payload = {"code": await fresh_code(db_session, enrolled.user.id, enrolled.secret)}
    response = await client.post(
        f"{API}/auth/mfa/step-up", headers=bearer(enrolled.access_token), json=payload
    )
    assert response.status_code == 200, response.text
    token: str = response.json()["step_up_token"]
    return token
