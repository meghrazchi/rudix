"""Coverage for member password, role and session-revocation paths in team.py."""

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.interfaces.http import team as team_http
from app.main import app
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.account_email_support import published  # noqa: F401


@pytest_asyncio.fixture
async def client(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> AsyncClient:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncSession:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="Team Cov", slug=f"tc-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def _member(
    db: AsyncSession, org: Organization, role: OrganizationRole
) -> tuple[User, OrganizationMember]:
    user = User(
        organization_id=org.id,
        external_auth_id=f"tc-{uuid4().hex[:8]}",
        email=f"tc-{uuid4().hex[:8]}@example.com",
        display_name="TC User",
    )
    db.add(user)
    await db.flush()
    member = OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value)
    db.add(member)
    await db.commit()
    return user, member


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


def test_principal_helpers_reject_missing_or_invalid_context() -> None:
    cases = [
        (team_http._organization_id_from_principal, SimpleNamespace(organization_id=None)),
        (team_http._organization_id_from_principal, SimpleNamespace(organization_id="x")),
        (team_http._user_id_from_principal, SimpleNamespace(user_id="x")),
    ]
    details = []
    for helper, principal in cases:
        with pytest.raises(HTTPException) as exc:
            helper(principal)  # type: ignore[arg-type]
        assert exc.value.status_code == 403
        details.append(exc.value.detail)
    assert details == [
        "No active organization context for principal",
        "Principal organization context is invalid",
        "Principal user context is invalid",
    ]


def test_parse_member_id_and_request_id() -> None:
    with pytest.raises(HTTPException) as exc:
        team_http._parse_member_id("bad")
    assert (exc.value.status_code, exc.value.detail) == (404, "Member not found")
    with_state = SimpleNamespace(state=SimpleNamespace(request_id="r1"), headers={})
    with_header = SimpleNamespace(state=SimpleNamespace(), headers={"x-request-id": "r2"})
    assert team_http._request_id_from_request(with_state) == "r1"  # type: ignore[arg-type]
    assert team_http._request_id_from_request(with_header) == "r2"  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_set_member_password_resets_lockout_and_activates_account(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin, _ = await _member(db_session, org, OrganizationRole.admin)
    target, target_member = await _member(db_session, org, OrganizationRole.member)
    target.failed_login_attempts = 5
    target.account_locked_at = datetime.now(UTC)
    target.account_locked_until = datetime.now(UTC) + timedelta(hours=1)
    target.password_state = "locked"
    await db_session.commit()

    response = await client.post(
        f"/api/v1/team/members/{target_member.id}/set-password",
        json={"password": "a-Strong-passphrase-1"},
        headers=_h(admin, org),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"member_id": str(target_member.id), "password_set": True}

    await db_session.refresh(target)
    assert target.hashed_password is not None
    assert "a-Strong-passphrase-1" not in target.hashed_password
    assert target.password_state == "active"
    assert target.failed_login_attempts == 0
    assert target.account_locked_at is None
    assert target.account_locked_until is None
    assert target.password_changed_at is not None


@pytest.mark.asyncio
async def test_set_member_password_validates_input_and_scopes_to_organization(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    other_org = await _org(db_session)
    admin, _ = await _member(db_session, org, OrganizationRole.admin)
    plain, plain_member = await _member(db_session, org, OrganizationRole.member)
    _, foreign_member = await _member(db_session, other_org, OrganizationRole.member)

    too_short = await client.post(
        f"/api/v1/team/members/{plain_member.id}/set-password",
        json={"password": "short"},
        headers=_h(admin, org),
    )
    assert too_short.status_code == 422
    for member_id in ("not-a-uuid", str(uuid4()), str(foreign_member.id)):
        missing = await client.post(
            f"/api/v1/team/members/{member_id}/set-password",
            json={"password": "a-Strong-passphrase-1"},
            headers=_h(admin, org),
        )
        assert missing.status_code == 404
        assert missing.json()["detail"] == "Member not found"
    forbidden = await client.post(
        f"/api/v1/team/members/{plain_member.id}/set-password",
        json={"password": "a-Strong-passphrase-1"},
        headers=_h(plain, org),
    )
    assert forbidden.status_code == 403
    await db_session.refresh(plain)
    assert plain.hashed_password is None


@pytest.mark.asyncio
async def test_role_update_rejects_missing_unknown_and_invalid_inputs(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    other_org = await _org(db_session)
    admin, _ = await _member(db_session, org, OrganizationRole.admin)
    _, target_member = await _member(db_session, org, OrganizationRole.member)
    _, foreign_member = await _member(db_session, other_org, OrganizationRole.member)
    url = f"/api/v1/team/members/{target_member.id}/role"

    neither = await client.patch(url, json={}, headers=_h(admin, org))
    assert neither.status_code == 422
    assert neither.json()["detail"] == "Either role or custom_role_id must be provided"

    bad_custom = await client.patch(
        url, json={"custom_role_id": "not-a-uuid"}, headers=_h(admin, org)
    )
    assert bad_custom.status_code == 422
    assert bad_custom.json()["detail"] == "custom_role_id is not a valid UUID"

    for member_id in ("bad", str(uuid4()), str(foreign_member.id)):
        response = await client.patch(
            f"/api/v1/team/members/{member_id}/role",
            json={"role": "viewer"},
            headers=_h(admin, org),
        )
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_role_update_with_custom_role_keeps_or_replaces_builtin_role(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    admin, _ = await _member(db_session, org, OrganizationRole.admin)
    _, target_member = await _member(db_session, org, OrganizationRole.member)
    url = f"/api/v1/team/members/{target_member.id}/role"
    custom_id = uuid4()

    kept = await client.patch(url, json={"custom_role_id": str(custom_id)}, headers=_h(admin, org))
    assert kept.status_code == 200, kept.text
    assert kept.json()["role"] == "member"
    await db_session.refresh(target_member)
    assert target_member.custom_role_id == custom_id

    replaced = await client.patch(
        url, json={"role": "reviewer", "custom_role_id": str(custom_id)}, headers=_h(admin, org)
    )
    assert replaced.status_code == 200
    assert replaced.json()["role"] == "reviewer"

    cleared = await client.patch(url, json={"role": "viewer"}, headers=_h(admin, org))
    assert cleared.json()["role"] == "viewer"
    await db_session.refresh(target_member)
    assert target_member.custom_role_id is None


@pytest.mark.asyncio
async def test_downgrading_an_admin_revokes_only_their_active_sessions(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    owner, _ = await _member(db_session, org, OrganizationRole.owner)
    target, target_member = await _member(db_session, org, OrganizationRole.admin)
    bystander, _ = await _member(db_session, org, OrganizationRole.admin)

    def _session(user: User) -> AuthRefreshSession:
        return AuthRefreshSession(
            organization_id=org.id,
            user_id=user.id,
            session_id=uuid4(),
            refresh_token_hash=uuid4().hex + uuid4().hex,
            refresh_token_jti=uuid4().hex,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )

    target_session = _session(target)
    bystander_session = _session(bystander)
    db_session.add_all([target_session, bystander_session])
    await db_session.commit()

    response = await client.patch(
        f"/api/v1/team/members/{target_member.id}/role",
        json={"role": "viewer"},
        headers=_h(owner, org),
    )
    assert response.status_code == 200
    rows = (await db_session.execute(select(AuthRefreshSession))).scalars().all()
    by_id = {row.id: row for row in rows}
    assert by_id[target_session.id].revoked_at is not None
    assert by_id[target_session.id].revoked_reason == "role_downgrade"
    assert by_id[bystander_session.id].revoked_at is None


@pytest.mark.asyncio
async def test_lateral_role_change_does_not_revoke_sessions(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    owner, _ = await _member(db_session, org, OrganizationRole.owner)
    target, target_member = await _member(db_session, org, OrganizationRole.member)
    session_row = AuthRefreshSession(
        organization_id=org.id,
        user_id=target.id,
        session_id=uuid4(),
        refresh_token_hash=uuid4().hex + uuid4().hex,
        refresh_token_jti=uuid4().hex,
        expires_at=datetime.now(UTC) + timedelta(days=1),
    )
    db_session.add(session_row)
    await db_session.commit()

    response = await client.patch(
        f"/api/v1/team/members/{target_member.id}/role",
        json={"role": "admin"},
        headers=_h(owner, org),
    )
    assert response.status_code == 200
    await db_session.refresh(session_row)
    assert session_row.revoked_at is None


@pytest.mark.asyncio
async def test_remove_and_deactivate_owner_rules_with_multiple_owners(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org(db_session)
    other_org = await _org(db_session)
    owner, _ = await _member(db_session, org, OrganizationRole.owner)
    _, second_owner_member = await _member(db_session, org, OrganizationRole.owner)
    _, foreign_member = await _member(db_session, other_org, OrganizationRole.member)

    removed = await client.delete(
        f"/api/v1/team/members/{second_owner_member.id}", headers=_h(owner, org)
    )
    assert removed.status_code == 409
    assert removed.json()["detail"] == "Owner cannot be removed"

    for path in (f"{foreign_member.id}", "bad", str(uuid4())):
        assert (
            await client.delete(f"/api/v1/team/members/{path}", headers=_h(owner, org))
        ).status_code == 404
        assert (
            await client.post(f"/api/v1/team/members/{path}/deactivate", headers=_h(owner, org))
        ).status_code == 404

    deactivated = await client.post(
        f"/api/v1/team/members/{second_owner_member.id}/deactivate", headers=_h(owner, org)
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["role"] == "owner"


@pytest.mark.asyncio
async def test_reinviting_existing_member_updates_role_but_never_demotes_owner(
    client: AsyncClient,
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    org = await _org(db_session)
    owner, _ = await _member(db_session, org, OrganizationRole.owner)
    existing, _ = await _member(db_session, org, OrganizationRole.member)

    changed = await client.post(
        "/api/v1/team/members/invite",
        json={"email": existing.email.upper(), "role": "viewer", "name": "New Name"},
        headers=_h(owner, org),
    )
    assert changed.status_code == 201, changed.text
    assert changed.json()["member"]["role"] == "viewer"
    assert changed.json()["invited"] is False
    await db_session.refresh(existing)
    assert existing.display_name == "New Name"

    demote_owner = await client.post(
        "/api/v1/team/members/invite",
        json={"email": owner.email, "role": "viewer"},
        headers=_h(owner, org),
    )
    assert demote_owner.status_code == 201
    assert demote_owner.json()["member"]["role"] == "owner"
    assert [(call["kind"], call["user_id"]) for call in published] == [
        ("invite", str(existing.id)),
        ("role_changed", str(existing.id)),
        ("invite", str(owner.id)),
    ]
    assert published[1]["details"]["old_role"] == "member"
    assert published[1]["details"]["new_role"] == "viewer"
