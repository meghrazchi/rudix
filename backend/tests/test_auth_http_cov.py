# ruff: noqa: I001
from tests.cov_http3_support import seed_org, seed_principal  # sets env defaults first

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
from app.interfaces.http import auth_common
from app.models.enums import OrganizationRole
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
    monkeypatch.setattr(auth_common.sliding_window, "check", _deny)
    r = await cov_client.post("/api/v1/auth/login", json={"email": "a@b.co", "password": "x"})
    assert r.status_code == 429
    assert r.headers["retry-after"] == "17"
    assert r.json()["detail"]["code"] == "rate_limit_exceeded"
    assert calls and "auth:login:a@b.co" in calls[0]


def test_pure_helpers_cover_edge_inputs() -> None:
    assert auth_module._display_name_from_email("@x.com") == "Rudix User"
    assert auth_module._display_name_from_email("--@x.com") == "Rudix User"
    assert auth_module._display_name_from_email("ann_lee@x.com") == "Ann Lee"
    assert auth_module._workspace_slug_from_email("@x.com").startswith("workspace-")
    assert auth_module._workspace_slug_from_email("A.b@x.com").startswith("a-b-")
    assert auth_module._organization_uuid_from_claim({"org_id": "nope"}) is None
    assert auth_module._organization_uuid_from_claim({"org_id": 5}) is None
    assert auth_module._session_id_from_claims({"jti": "  "}) is None
    assert auth_module._session_id_from_claims({"jti": "abc"}) == "abc"
    # the session_id claim wins over the per-token jti; legacy tokens fall back to the jti
    claims = {"session_id": "sess", "jti": "tok"}
    assert auth_module._session_id_from_claims(claims) == "sess"
    assert auth_module._session_id_from_claims({"session_id": " ", "jti": "tok"}) == "tok"
    assert auth_module._session_id_from_claims({"session_id": 7}) is None


@pytest.mark.asyncio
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


@pytest.mark.asyncio
async def test_session_id_is_stable_across_refresh_and_logout_audit(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    """Refresh/logout audits and GET /auth/session report the server-side session id."""
    user, _ = await _seed_password_user(db_session)
    first = await _login(cov_client, user.email)
    r = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert r.status_code == 200, r.text
    new_refresh = r.cookies.get("rudix_refresh_token")
    cov_client.cookies.clear()
    current = await cov_client.get(
        "/api/v1/auth/session", headers={"Authorization": f"Bearer {r.json()['access_token']}"}
    )
    assert current.status_code == 200
    assert current.json()["session_id"] == first["session_id"]

    out = await cov_client.post("/api/v1/auth/logout", json={"refresh_token": new_refresh})
    assert out.status_code == 200
    rows = (
        await db_session.execute(
            select(AuditLog.action, AuditLog.metadata_json).where(
                AuditLog.action.in_(["auth.token.refresh.succeeded", "auth.logout.completed"])
            )
        )
    ).all()
    by_action = {action: meta for action, meta in rows}
    assert by_action["auth.token.refresh.succeeded"]["session_id"] == first["session_id"]
    assert by_action["auth.token.refresh.succeeded"]["previous_session_id"] == first["session_id"]
    assert by_action["auth.logout.completed"]["session_id"] == first["session_id"]

    # the old refresh token is still refused (reuse detection unchanged)
    reuse = await cov_client.post(
        "/api/v1/auth/token/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert reuse.status_code in (401, 403)
