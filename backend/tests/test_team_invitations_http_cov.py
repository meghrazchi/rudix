"""Error and edge paths of the team invitation routes (resend, revoke, accept)."""

import os
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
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
from app.domains.team.services.invitation_service import (
    generate_invite_token,
    hash_invite_token,
    invite_expires_at,
)
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_invitation import OrganizationInvitation
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.account_email_support import published  # noqa: F401

BASE = "/api/v1/team/invitations"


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


async def _admin(
    db: AsyncSession, role: OrganizationRole = OrganizationRole.admin
) -> tuple[User, Organization]:
    org = Organization(name="Inv Cov", slug=f"ic-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"ic-{uuid4().hex[:8]}",
        email=f"ic-{uuid4().hex[:8]}@example.com",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role.value))
    await db.commit()
    return user, org


def _h(user: User, org: Organization) -> dict[str, str]:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


async def _invited_user(db: AsyncSession, org: Organization, email: str) -> User:
    user = User(organization_id=org.id, external_auth_id=f"invite::{uuid4()}", email=email)
    db.add(user)
    await db.commit()
    return user


async def _invitation(
    db: AsyncSession, org: Organization, **fields: Any
) -> tuple[str, OrganizationInvitation]:
    token = generate_invite_token()
    inv = OrganizationInvitation(
        organization_id=org.id,
        email=fields.pop("email", f"inv-{uuid4().hex[:6]}@example.com"),
        role="member",
        token_hash=hash_invite_token(token),
        status=fields.pop("status", "pending"),
        expires_at=fields.pop("expires_at", invite_expires_at()),
        resend_count=0,
        **fields,
    )
    db.add(inv)
    await db.commit()
    return token, inv


@pytest.mark.asyncio
async def test_resend_is_rate_limited_after_a_recent_send(
    client: AsyncClient,
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    admin, org = await _admin(db_session)
    _, inv = await _invitation(db_session, org, last_sent_at=datetime.now(UTC))

    response = await client.post(f"{BASE}/{inv.id}/resend", headers=_h(admin, org))
    assert response.status_code == 429
    assert response.json()["detail"] == "Please wait before resending this invitation"
    assert published == []
    await db_session.refresh(inv)
    assert inv.resend_count == 0


@pytest.mark.asyncio
async def test_resend_sends_email_to_invitee_after_cooldown(
    client: AsyncClient,
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    admin, org = await _admin(db_session)
    invited = await _invited_user(db_session, org, "late@example.com")
    _, inv = await _invitation(
        db_session,
        org,
        email="late@example.com",
        last_sent_at=datetime.now(UTC) - timedelta(days=1),
    )
    before = inv.token_hash

    response = await client.post(f"{BASE}/{inv.id}/resend", headers=_h(admin, org))
    assert response.status_code == 200, response.text
    assert [call["kind"] for call in published] == ["invite"]
    assert published[0]["user_id"] == str(invited.id)
    assert published[0]["details"] == {"invitation_id": str(inv.id)}
    await db_session.refresh(inv)
    assert inv.token_hash != before
    assert inv.resend_count == 1


@pytest.mark.asyncio
async def test_resend_and_revoke_reject_unknown_foreign_and_closed_invitations(
    client: AsyncClient,
    db_session: AsyncSession,
    published: list[dict[str, Any]],  # noqa: F811
) -> None:
    admin, org = await _admin(db_session)
    _, other_org = await _admin(db_session)
    _, foreign = await _invitation(db_session, other_org)
    _, accepted = await _invitation(db_session, org, status="accepted")
    _, revoked = await _invitation(db_session, org, status="revoked")

    for target in ("not-a-uuid", str(uuid4()), str(foreign.id)):
        for action in ("resend", "revoke"):
            response = await client.post(f"{BASE}/{target}/{action}", headers=_h(admin, org))
            assert response.status_code == 404, (target, action)
            assert response.json()["detail"] == "Invitation not found"

    resend_closed = await client.post(f"{BASE}/{accepted.id}/resend", headers=_h(admin, org))
    assert resend_closed.status_code == 409
    assert resend_closed.json()["detail"] == "Invitation is accepted and cannot be resent"
    revoke_closed = await client.post(f"{BASE}/{revoked.id}/revoke", headers=_h(admin, org))
    assert revoke_closed.status_code == 409
    assert revoke_closed.json()["detail"] == "Invitation is already revoked"
    assert published == []
    await db_session.refresh(foreign)
    assert foreign.status == "pending"


@pytest.mark.asyncio
async def test_accept_rejects_used_revoked_and_orphaned_invitations(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org = await _admin(db_session)
    accepted_token, _ = await _invitation(db_session, org, status="accepted")
    revoked_token, _ = await _invitation(db_session, org, status="revoked")
    orphan_token, _ = await _invitation(db_session, org, email="nobody@example.com")

    for token, status_code, detail in (
        (accepted_token, 409, "Invitation has already been accepted"),
        (revoked_token, 410, "Invitation has been revoked"),
        (orphan_token, 404, "Invited user record not found"),
    ):
        response = await client.post(f"{BASE}/accept", json={"token": token})
        assert (response.status_code, response.json()["detail"]) == (status_code, detail)


@pytest.mark.asyncio
async def test_accept_expired_pending_invitation_marks_it_expired(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org = await _admin(db_session)
    token, inv = await _invitation(
        db_session, org, expires_at=datetime.now(UTC) - timedelta(hours=1)
    )

    first = await client.post(f"{BASE}/accept", json={"token": token})
    assert first.status_code == 410
    assert first.json()["detail"] == "Invitation has expired"
    await db_session.refresh(inv)
    assert inv.status == "expired"
    again = await client.post(f"{BASE}/accept", json={"token": token})
    assert again.status_code == 410


@pytest.mark.asyncio
async def test_accept_with_password_activates_account_and_clears_lockout(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org = await _admin(db_session)
    email = f"newbie-{uuid4().hex[:6]}@example.com"
    invitee = User(
        organization_id=org.id,
        external_auth_id=f"invite::{uuid4()}",
        email=email,
        display_name="Newbie",
        failed_login_attempts=4,
        account_locked_at=datetime.now(UTC),
    )
    db_session.add(invitee)
    await db_session.commit()
    token, inv = await _invitation(db_session, org, email=email)

    response = await client.post(
        f"{BASE}/accept", json={"token": token, "password": "a-Strong-passphrase-1"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["accepted"] is True
    assert response.json()["email"] == email
    await db_session.refresh(invitee)
    assert invitee.password_state == "active"
    assert invitee.hashed_password and "passphrase" not in invitee.hashed_password
    assert invitee.failed_login_attempts == 0
    assert invitee.account_locked_at is None
    await db_session.refresh(inv)
    assert inv.status == "accepted"
