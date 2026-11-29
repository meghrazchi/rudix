# ruff: noqa: I001
from tests.cov_http3_support import seed_org, seed_principal, seed_user

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import PasswordHashConfig, build_password_hasher, hash_password
from app.auth.session_repository import AuthSessionRepository
from app.interfaces.http import security_settings as sec
from app.models.enums import OrganizationRole
from app.models.governance import OrganizationGovernancePolicy
from app.models.org_sso_config import OrgSSOConfig
from app.models.usage import AuditLog

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/security"
_hasher = build_password_hasher(
    PasswordHashConfig(
        memory_cost=65536, time_cost=3, parallelism=1, hash_length=32, salt_length=16
    )
)


def test_parse_device_and_audit_summary() -> None:
    assert sec._parse_device(None) == "Unknown device"
    assert sec._parse_device("Mozilla (Windows NT) Chrome/1") == "Chrome on Windows"
    assert sec._parse_device("Firefox Linux") == "Firefox on Linux"
    assert sec._parse_device("Safari (iPhone)") == "Safari on iOS"
    assert sec._parse_device("Mac Safari") == "Safari on macOS"
    assert sec._parse_device("Edge Android") == "Edge on Android"
    assert sec._parse_device("curl/8") == "Browser on Unknown OS"
    assert sec._audit_summary("document.delete", "document_chunk") == "Document Chunk deleted"
    assert sec._audit_summary("x.frobnicate", "thing") == "Thing frobnicate"


async def _audit_actions(db: AsyncSession) -> list[str]:
    return list((await db.execute(select(AuditLog.action))).scalars().all())


@pytest.mark.asyncio
async def test_sessions_endpoints(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.member)
    # The bearer token is not backed by a refresh-session row: nothing is listed yet.
    r = await cov_client.get(f"{BASE}/sessions", headers=headers)
    assert r.status_code == 200
    assert r.json() == {"items": []}

    other_session = uuid4()
    await AuthSessionRepository().create_session(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        session_id=other_session,
        refresh_token_hash="h" * 64,
        refresh_token_jti=uuid4().hex,
        device_name=None,
        user_agent="Chrome on Mac",
        ip_address="203.0.113.7",
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    await db_session.commit()
    r = await cov_client.get(f"{BASE}/sessions", headers=headers)
    assert r.status_code == 200
    [item] = r.json()["items"]
    assert item["id"] == str(other_session)
    assert item["is_current"] is False
    assert item["device"] == "Chrome on macOS"
    assert item["ip_address"] == "203.0.113.7"

    # the legacy "session id == user id" form still refuses to revoke the current session
    r = await cov_client.delete(f"{BASE}/sessions/{user.id}", headers=headers)
    assert r.status_code == 409
    r = await cov_client.delete(f"{BASE}/sessions/{uuid4()}", headers=headers)
    assert r.status_code == 404
    r = await cov_client.delete(f"{BASE}/sessions/not-a-uuid", headers=headers)
    assert r.status_code == 404
    r = await cov_client.delete(f"{BASE}/sessions/{other_session}", headers=headers)
    assert r.status_code == 204
    assert (await cov_client.get(f"{BASE}/sessions", headers=headers)).json() == {"items": []}
    assert "auth.session.revoked" in await _audit_actions(db_session)

    r = await cov_client.post(f"{BASE}/sessions/revoke-all", headers=headers)
    assert r.json() == {"revoked_count": 0}
    assert (await cov_client.get(f"{BASE}/sessions")).status_code == 401


@pytest.mark.asyncio
async def test_login_policy_reflects_and_toggles_sso(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.get(f"{BASE}/login-policy", headers=headers)
    assert r.status_code == 200
    assert r.json() == {
        "domain_allowlist": [],
        "session_timeout_hours": None,
        "sso_required": False,
        "invite_only": False,
        "mfa_required": False,
        "mfa_grace_period_days": 7,
        "mfa_required_since": None,
    }

    db_session.add(
        OrgSSOConfig(
            organization_id=org.id,
            sso_type="saml",
            domain="corp.example.com",
            enabled=True,
            sp_entity_id="sp",
            sp_acs_url="http://localhost/acs",
        )
    )
    await db_session.commit()
    r = await cov_client.get(f"{BASE}/login-policy", headers=headers)
    assert r.json()["sso_required"] is True
    assert r.json()["domain_allowlist"] == ["corp.example.com"]

    r = await cov_client.patch(
        f"{BASE}/login-policy", headers=headers, json={"sso_required": False}
    )
    assert r.status_code == 200
    assert r.json()["sso_required"] is False
    r = await cov_client.patch(f"{BASE}/login-policy", headers=headers, json={"invite_only": True})
    assert r.status_code == 200
    assert r.json()["sso_required"] is False

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    assert (await cov_client.get(f"{BASE}/login-policy", headers=member_headers)).status_code == 403
    r = await cov_client.patch(f"{BASE}/login-policy", headers=member_headers, json={})
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_login_policy_patch_without_sso_config(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.owner)
    r = await cov_client.patch(f"{BASE}/login-policy", headers=headers, json={"sso_required": True})
    assert r.status_code == 200
    assert r.json()["sso_required"] is False


@pytest.mark.asyncio
async def test_posture_and_audit_events_are_org_scoped(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    other_user, other_org, _ = await seed_principal(db_session, OrganizationRole.admin)

    db_session.add(
        AuditLog(
            organization_id=other_org.id,
            user_id=other_user.id,
            action="document.delete",
            resource_type="document",
        )
    )
    await db_session.commit()

    r = await cov_client.get(f"{BASE}/posture", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["tool_policy_enforced"] is None
    assert body["last_audit_at"] is None
    assert body["tenant_isolation"] is True and body["citation_validation"] is True

    db_session.add(
        OrganizationGovernancePolicy(organization_id=org.id, admin_only_model_selection=True)
    )
    db_session.add(
        AuditLog(
            organization_id=org.id,
            user_id=user.id,
            action="document.upload",
            resource_type="document",
        )
    )
    db_session.add(
        AuditLog(
            organization_id=org.id,
            user_id=None,
            action="system.index",
            resource_type="document_chunk",
        )
    )
    await db_session.commit()

    r = await cov_client.get(f"{BASE}/posture", headers=headers)
    assert r.json()["tool_policy_enforced"] is True
    assert r.json()["last_audit_at"] is not None

    r = await cov_client.get(f"{BASE}/audit-events?limit=1", headers=headers)
    assert r.status_code == 200
    assert r.json()["total"] == 2
    assert len(r.json()["items"]) == 1

    r = await cov_client.get(f"{BASE}/audit-events", headers=headers)
    items = r.json()["items"]
    assert {i["event_type"] for i in items} == {"document.upload", "system.index"}
    by_type = {i["event_type"]: i for i in items}
    assert by_type["document.upload"]["actor_email"] == user.email
    assert by_type["document.upload"]["summary"] == "Document uploaded"
    assert by_type["system.index"]["actor_email"] is None
    assert by_type["system.index"]["summary"] == "Document Chunk indexed"

    assert (
        await cov_client.get(f"{BASE}/audit-events?limit=0", headers=headers)
    ).status_code == 422


async def _password_user(db: AsyncSession, password: str | None = "old-password-1"):
    org = await seed_org(db)
    user, headers = await seed_user(db, org, OrganizationRole.member)
    if password:
        user.hashed_password = hash_password(password, _hasher)
        user.password_state = "active"
        await db.commit()
    return user, headers


@pytest.mark.asyncio
async def test_change_password_validation_and_success(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, headers = await _password_user(db_session)
    url = f"{BASE}/change-password"

    def payload(cur: str, new: str, conf: str | None = None) -> dict[str, str]:
        return {
            "current_password": cur,
            "new_password": new,
            "confirm_new_password": new if conf is None else conf,
        }

    r = await cov_client.post(
        url, headers=headers, json=payload("old-password-1", "newpass123", "x")
    )
    assert r.status_code == 422 and "do not match" in r.json()["detail"]
    r = await cov_client.post(url, headers=headers, json=payload("old-password-1", "short"))
    assert r.status_code == 422 and "at least 8" in r.json()["detail"]
    r = await cov_client.post(url, headers=headers, json=payload("old-password-1", "x" * 129))
    assert r.status_code == 422 and "128" in r.json()["detail"]
    r = await cov_client.post(url, headers=headers, json=payload("wrong-password", "newpass123"))
    assert r.status_code == 401
    assert r.json()["detail"] == "Current password is incorrect."

    r = await cov_client.post(url, headers=headers, json=payload("old-password-1", "newpass123"))
    assert r.status_code == 204
    await db_session.refresh(user)
    assert user.password_changed_at is not None
    assert sec.verify_password("newpass123", user.hashed_password, sec._password_hasher)
    assert not sec.verify_password("old-password-1", user.hashed_password, sec._password_hasher)
    assert "user.password.changed" in await _audit_actions(db_session)


@pytest.mark.asyncio
async def test_change_password_without_local_password(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, headers = await _password_user(db_session, password=None)
    r = await cov_client.post(
        f"{BASE}/change-password",
        headers=headers,
        json={
            "current_password": "whatever",
            "new_password": "newpass123",
            "confirm_new_password": "newpass123",
        },
    )
    assert r.status_code == 422
    assert "not available for your account type" in r.json()["detail"]
