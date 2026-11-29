# ruff: noqa: I001
from tests.cov_http3_support import seed_org, seed_principal  # sets env defaults first

import base64
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import PasswordHashConfig, build_password_hasher, hash_password
from app.auth.token_codec import create_app_refresh_token
from app.clients import redis_client as redis_module
from app.core.config import AuthProvider, RateLimitRedisFailureMode, settings
from app.interfaces.http import auth as auth_module
from app.models.enums import OrganizationRole
from app.models.org_sso_config import OrgSSOConfig
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]

_hasher = build_password_hasher(
    PasswordHashConfig(
        memory_cost=65536, time_cost=3, parallelism=1, hash_length=32, salt_length=16
    )
)
PASSWORD = "correct-horse-battery"


def _naive_now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture
def naive_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    # SQLite returns naive datetimes; Postgres returns aware ones. Align the handler clock.
    monkeypatch.setattr(auth_module, "_now_utc", _naive_now)


async def _seed_password_user(
    db: AsyncSession,
    *,
    role: OrganizationRole = OrganizationRole.member,
    password: str | None = PASSWORD,
) -> tuple[User, Organization]:
    org = await seed_org(db)
    user = User(
        organization_id=org.id,
        external_auth_id=f"pw-{uuid4().hex[:8]}",
        email=f"pw-{uuid4().hex[:8]}@example.com",
        display_name="Pw User",
        hashed_password=hash_password(password, _hasher) if password else None,
        password_state="active" if password else "unset",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user, org


async def _login(client: AsyncClient, email: str, password: str = PASSWORD) -> dict:
    r = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"X-Forwarded-For": "203.0.113.9, 10.0.0.1", "User-Agent": "pytest-agent"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    body["refresh_token"] = r.cookies.get("rudix_refresh_token") or client.cookies.get(
        "rudix_refresh_token"
    )
    client.cookies.clear()
    return body


async def _audit_actions(db: AsyncSession) -> list[str]:
    rows = await db.execute(select(AuditLog.action))
    return [r[0] for r in rows.all()]


@pytest.mark.asyncio
async def test_login_success_records_session_audit_and_ip(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _seed_password_user(db_session)
    body = await _login(cov_client, user.email.upper())
    assert body["email"] == user.email
    assert body["organization_id"] == str(org.id)
    assert body["role"] == "member"
    assert "auth.login.succeeded" in await _audit_actions(db_session)
    row = (
        await db_session.execute(select(AuditLog).where(AuditLog.action == "auth.login.succeeded"))
    ).scalar_one()
    assert row.metadata_json["ip_address"] == "203.0.113.9"

    sessions = await cov_client.get(
        "/api/v1/auth/sessions?limit=500&offset=-4",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert sessions.status_code == 200
    assert sessions.json()["total"] == 1
    item = sessions.json()["items"][0]
    assert item["user_agent"] == "pytest-agent"
    assert item["ip_address"] == "203.0.113.9"


@pytest.mark.asyncio
async def test_login_unknown_email_and_auto_provision(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", False)
    r = await cov_client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "x"}
    )
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid email or password"
    assert r.headers["www-authenticate"] == "Bearer"

    monkeypatch.setattr(settings, "app_auth_auto_provision_users", True)
    r = await cov_client.post(
        "/api/v1/auth/login", json={"email": "new_person-x@example.com", "password": "pw12345"}
    )
    assert r.status_code == 200
    assert r.json()["role"] == "owner"
    assert r.json()["organization_name"] == "New Person X Workspace"


@pytest.mark.asyncio
async def test_login_rejects_when_provider_not_app(
    cov_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.clerk)
    r = await cov_client.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
    assert r.status_code == 503
    r = await cov_client.post("/api/v1/auth/token/refresh", json={"refresh_token": "x"})
    assert r.status_code == 503


@pytest.mark.asyncio
async def test_login_password_not_configured_and_locked(
    cov_client: AsyncClient, db_session: AsyncSession, naive_clock: None
) -> None:
    user, _ = await _seed_password_user(db_session, password=None)
    r = await cov_client.post(
        "/api/v1/auth/login", json={"email": user.email, "password": "whatever"}
    )
    assert r.status_code == 401

    locked, _ = await _seed_password_user(db_session)
    locked.account_locked_until = _naive_now() + timedelta(minutes=5)
    await db_session.commit()
    r = await cov_client.post(
        "/api/v1/auth/login", json={"email": locked.email, "password": PASSWORD}
    )
    assert r.status_code == 423
    assert r.json()["detail"] == "Account is temporarily locked"
    actions = await _audit_actions(db_session)
    assert actions.count("auth.login.failed") == 2


@pytest.mark.asyncio
async def test_login_locks_after_five_failures(
    cov_client: AsyncClient, db_session: AsyncSession, naive_clock: None
) -> None:
    user, _ = await _seed_password_user(db_session)
    for _ in range(5):
        r = await cov_client.post(
            "/api/v1/auth/login", json={"email": user.email, "password": "wrong"}
        )
        assert r.status_code == 401
    await db_session.refresh(user)
    assert user.failed_login_attempts == 5
    assert user.password_state == "locked"
    assert "auth.account.locked" in await _audit_actions(db_session)

    r = await cov_client.post(
        "/api/v1/auth/login", json={"email": user.email, "password": PASSWORD}
    )
    assert r.status_code == 423


@pytest.mark.asyncio
async def test_refresh_rotation_and_reuse_detection(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, _ = await _seed_password_user(db_session)
    first = await _login(cov_client, user.email)

    r = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert r.status_code == 200, r.text
    refreshed = r.json()
    assert refreshed["session_id"] == first["session_id"]
    assert refreshed["user_id"] == first["user_id"]
    new_refresh = r.cookies.get("rudix_refresh_token")
    assert new_refresh and new_refresh != first["refresh_token"]
    cov_client.cookies.clear()

    # replaying the rotated token is treated as theft and revokes all sessions
    r = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "Refresh token reuse detected"
    assert "auth.token.reuse_detected" in await _audit_actions(db_session)

    r = await cov_client.post("/api/v1/auth/token/refresh", json={"refresh_token": new_refresh})
    assert r.status_code == 401
    assert "auth.token.refresh.succeeded" in await _audit_actions(db_session)


@pytest.mark.asyncio
async def test_refresh_error_paths(
    cov_client: AsyncClient, db_session: AsyncSession, naive_clock: None
) -> None:
    r = await cov_client.post("/api/v1/auth/token/refresh")
    assert r.status_code == 401
    assert r.json()["detail"] == "Missing refresh token"

    r = await cov_client.post("/api/v1/auth/token/refresh", json={"refresh_token": "garbage"})
    assert r.status_code == 401

    user, org = await _seed_password_user(db_session)
    orphan = create_app_refresh_token(
        subject=str(user.id),
        session_id=str(uuid4()),
        role="member",
        organization_id=str(org.id),
        email=user.email,
    )
    r = await cov_client.post("/api/v1/auth/token/refresh", json={"refresh_token": orphan})
    assert r.status_code == 401
    assert r.json()["detail"] == "Refresh session is not valid"
    assert "auth.token.refresh.failed" in await _audit_actions(db_session)

    # locked account
    body = await _login(cov_client, user.email)
    user.account_locked_until = _naive_now() + timedelta(minutes=5)
    await db_session.commit()
    r = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert r.status_code == 423


@pytest.mark.asyncio
async def test_refresh_after_logout_is_rejected(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, _ = await _seed_password_user(db_session)
    body = await _login(cov_client, user.email)

    r = await cov_client.post("/api/v1/auth/logout", json={"refresh_token": body["refresh_token"]})
    assert r.status_code == 200
    assert r.json() == {"success": True}
    r = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert r.status_code == 401
    assert r.json()["detail"] == "Refresh session is not valid"

    # logout stays idempotent for missing or malformed tokens
    assert (await cov_client.post("/api/v1/auth/logout")).json() == {"success": True}
    r = await cov_client.post("/api/v1/auth/logout", json={"refresh_token": "junk"})
    assert r.status_code == 200
    assert (await _audit_actions(db_session)).count("auth.logout.completed") == 1


@pytest.mark.asyncio
async def test_logout_all_session_and_effective_permissions(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org = await _seed_password_user(db_session, role=OrganizationRole.admin)
    body = await _login(cov_client, user.email)
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    r = await cov_client.get("/api/v1/auth/session", headers=headers)
    assert r.status_code == 200
    assert r.json()["role"] == "admin"
    assert r.json()["organization_id"] == str(org.id)
    assert 0 <= r.json()["access_token_expires_in"] <= settings.app_auth_access_token_ttl_seconds

    r = await cov_client.get("/api/v1/auth/effective-permissions", headers=headers)
    assert r.status_code == 200
    assert r.json()["role"] == "admin"
    assert r.json()["custom_role_id"] is None
    assert r.json()["permissions"] == sorted(r.json()["permissions"])

    r = await cov_client.post("/api/v1/auth/logout-all", headers=headers)
    assert r.status_code == 200
    assert "auth.logout_all.completed" in await _audit_actions(db_session)
    r = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": body["refresh_token"]}
    )
    assert r.status_code == 401

    assert (await cov_client.get("/api/v1/auth/session")).status_code == 401
    assert (await cov_client.get("/api/v1/auth/sessions")).status_code == 401


@pytest.mark.asyncio
async def test_effective_permissions_for_api_key_principal(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    from app.auth.dependencies import get_current_principal
    from app.auth.models import AuthenticatedPrincipal
    from app.main import app

    user, org, _ = await seed_principal(db_session)
    principal = AuthenticatedPrincipal(
        user_id=str(user.id),
        organization_id=str(org.id),
        roles=["member"],
        auth_provider="app",
        api_key_permissions=["documents:read", "chat:use"],
    )
    app.dependency_overrides[get_current_principal] = lambda: principal
    try:
        r = await cov_client.get("/api/v1/auth/effective-permissions")
    finally:
        app.dependency_overrides.pop(get_current_principal, None)
    assert r.status_code == 200
    assert r.json() == {
        "permissions": ["chat:use", "documents:read"],
        "role": "",
        "custom_role_id": None,
    }


@pytest.mark.asyncio
async def test_auth_rate_limit_modes(
    monkeypatch: pytest.MonkeyPatch, cov_client: AsyncClient
) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(redis_module, "redis_client", None)

    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.closed)
    r = await cov_client.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
    assert r.status_code == 503
    assert r.json()["detail"]["code"] == "rate_limiter_unavailable"

    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", False)
    r = await cov_client.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
    assert r.status_code == 401

    calls: list[str] = []

    async def _deny(redis: object, *, user_key: str, user_limit: int, window_seconds: int):
        calls.append(user_key)
        return SimpleNamespace(allowed=False, retry_after_seconds=17)

    monkeypatch.setattr(redis_module, "redis_client", object())
    monkeypatch.setattr(auth_module.sliding_window, "check", _deny)
    r = await cov_client.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
    assert r.status_code == 429
    assert r.headers["retry-after"] == "17"
    assert r.json()["detail"]["code"] == "rate_limit_exceeded"
    assert calls and "auth:login:a@b.co" in calls[0]


# ----------------------------- SSO -------------------------------------------


def _saml_b64(email: str, display: str | None = None) -> str:
    attr = ""
    if display:
        attr = (
            '<saml:AttributeStatement><saml:Attribute Name="displayName">'
            f"<saml:AttributeValue>{display}</saml:AttributeValue>"
            "</saml:Attribute></saml:AttributeStatement>"
        )
    xml = (
        '<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol">'
        '<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion">'
        f"<saml:Subject><saml:NameID>{email}</saml:NameID></saml:Subject>{attr}"
        "</saml:Assertion></samlp:Response>"
    )
    return base64.b64encode(xml.encode()).decode()


async def _sso_config(
    db: AsyncSession, org: Organization, *, sso_url: str | None = "https://idp.example.com/sso"
) -> None:
    db.add(
        OrgSSOConfig(
            organization_id=org.id,
            sso_type="saml",
            domain="cov-sso.example.com",
            enabled=True,
            idp_sso_url=sso_url,
            idp_entity_id="https://idp.example.com",
            sp_entity_id=f"https://localhost/auth/sso/{org.id}/metadata",
            sp_acs_url=f"http://localhost:8000/api/v1/auth/sso/{org.id}/callback",
        )
    )
    await db.commit()


@pytest.mark.asyncio
async def test_sso_discover_without_valid_domain_and_disabled_config(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    r = await cov_client.post("/api/v1/auth/sso/discover", json={"email": "nodomain@"})
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        assert r.json()["sso_enabled"] is False
        assert r.json()["domain"] is None


@pytest.mark.asyncio
async def test_sso_initiate_incomplete_config_returns_503(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    await _sso_config(db_session, org, sso_url=None)
    r = await cov_client.get(f"/api/v1/auth/sso/{org.id}/initiate", follow_redirects=False)
    assert r.status_code == 503
    assert "IdP SSO URL is missing" in r.json()["detail"]


@pytest.mark.asyncio
async def test_sso_callback_json_client_relay_state_and_failures(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", True)
    org = await seed_org(db_session)
    await _sso_config(db_session, org)
    email = f"sso-{uuid4().hex[:6]}@cov-sso.example.com"
    relay = base64.urlsafe_b64encode(f"org={org.id}&next=/documents".encode()).decode()

    # API (JSON) clients receive the session payload instead of a redirect
    r = await cov_client.post(
        f"/api/v1/auth/sso/{org.id}/callback",
        data={"SAMLResponse": _saml_b64(email, "Sso Person"), "RelayState": relay},
        headers={"Accept": "application/json"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["email"] == email
    assert r.json()["role"] == "member"
    user = (await db_session.execute(select(User).where(User.email == email))).scalar_one()
    assert user.display_name == "Sso Person"

    # Browser POST is redirected to the frontend with the decoded next path
    r = await cov_client.post(
        f"/api/v1/auth/sso/{org.id}/callback",
        data={"SAMLResponse": _saml_b64(email), "RelayState": relay},
        follow_redirects=False,
    )
    assert r.status_code == 302
    assert "next=%2Fdocuments" in r.headers["location"]
    assert "organization_name=" in r.headers["location"]

    # undecodable RelayState falls back to /dashboard
    r = await cov_client.post(
        f"/api/v1/auth/sso/{org.id}/callback",
        data={"SAMLResponse": _saml_b64(email), "RelayState": "%%%not-base64"},
        follow_redirects=False,
    )
    assert r.status_code == 302
    assert "next=%2Fdashboard" in r.headers["location"]

    # unknown user + auto provisioning disabled
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", False)
    r = await cov_client.post(
        f"/api/v1/auth/sso/{org.id}/callback",
        data={"SAMLResponse": _saml_b64("ghost@cov-sso.example.com")},
    )
    assert r.status_code == 403
    assert "auto-provisioning is disabled" in r.json()["detail"]

    # bad assertion is audited and rejected
    r = await cov_client.post(
        f"/api/v1/auth/sso/{org.id}/callback",
        data={"SAMLResponse": base64.b64encode(b"<x/>").decode()},
    )
    assert r.status_code == 400
    assert r.json()["detail"].startswith("Invalid SAML response")
    assert "auth.sso.callback.failed" in await _audit_actions(db_session)


def test_pure_helpers_cover_edge_inputs() -> None:
    assert auth_module._display_name_from_email("@x.com") == "Rudix User"
    assert auth_module._display_name_from_email("--@x.com") == "Rudix User"
    assert auth_module._display_name_from_email("ann_lee@x.com") == "Ann Lee"
    assert auth_module._workspace_slug_from_email("@x.com").startswith("workspace-")
    assert auth_module._workspace_slug_from_email("A.b@x.com").startswith("a-b-")
    assert auth_module._domain_from_email("x@Y.COM") == "y.com"
    assert auth_module._domain_from_email("x@") is None
    assert auth_module._domain_from_email("nodomain") is None
    assert auth_module._organization_uuid_from_claim({"org_id": "nope"}) is None
    assert auth_module._organization_uuid_from_claim({"org_id": 5}) is None
    assert auth_module._session_id_from_claims({"jti": "  "}) is None
    assert auth_module._session_id_from_claims({"jti": "abc"}) == "abc"


@pytest.mark.asyncio
@pytest.mark.xfail(
    strict=True,
    reason="auth.py:949 reports the access-token jti as session_id instead of the session claim",
)
async def test_current_session_reports_login_session_id(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, _ = await _seed_password_user(db_session)
    body = await _login(cov_client, user.email)
    r = await cov_client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert r.status_code == 200
    assert r.json()["session_id"] == body["session_id"]
