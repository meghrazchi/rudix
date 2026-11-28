"""Fixtures and helpers for the account recovery tests (0.9.0, A1)."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.auth.passwords import hash_password
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.auth.services import account_recovery_service as recovery
from app.domains.email.providers.base import AbstractEmailProvider, EmailMessage, SendResult
from app.domains.email.services.email_service import EmailService
from app.interfaces.http import auth_account
from app.interfaces.http.auth_common import _password_hasher
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

PASSWORD = "original-password-1"
NEW_PASSWORD = "brand-new-password-2"
_TOKEN_RE = re.compile(r"#token=([A-Za-z0-9_\-]+)")


class CapturingProvider(AbstractEmailProvider):
    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []

    @property
    def provider_name(self) -> str:
        return "console"

    async def send(self, message: EmailMessage) -> SendResult:
        self.messages.append(message)
        return SendResult(success=True, provider_message_id=f"msg-{len(self.messages)}")

    def last_token(self) -> str:
        assert self.messages, "no message captured"
        match = _TOKEN_RE.search(self.messages[-1].html_body)
        assert match is not None, "no token link in the message"
        return match.group(1)


@dataclass
class Enqueued:
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    fail: bool = False

    def __call__(self, task_name: str, kwargs: dict[str, Any]) -> None:
        self.calls.append((task_name, dict(kwargs)))
        if self.fail:
            raise RuntimeError("broker down")


@pytest.fixture
def enqueued(monkeypatch: pytest.MonkeyPatch) -> Enqueued:
    recorder = Enqueued()
    monkeypatch.setattr(auth_account, "enqueue_account_task", recorder)
    return recorder


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> CapturingProvider:
    monkeypatch.setattr(settings, "email_enabled", True)
    return CapturingProvider()


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Security emails queued through ``dispatch_email`` (never sent in tests)."""
    from app.workers import email_tasks

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(email_tasks, "dispatch_email", lambda **kwargs: calls.append(kwargs))
    return calls


@pytest_asyncio.fixture
async def account_client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "app_auth_auto_provision_users", False)
    get_auth_provider.cache_clear()

    async def _override() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def seed_user(
    db_session: AsyncSession,
    *,
    email: str | None = None,
    password: str | None = PASSWORD,
    is_active: bool = True,
    provisioned_by: str = "manual",
    verified: bool = False,
    created_at: datetime | None = None,
    organization: Organization | None = None,
) -> User:
    if organization is None:
        suffix = uuid4().hex[:8]
        organization = Organization(name=f"Recovery Org {suffix}", slug=f"recovery-{suffix}")
        db_session.add(organization)
        await db_session.flush()
    user = User(
        organization_id=organization.id,
        external_auth_id=f"user-{uuid4().hex[:8]}",
        email=email or f"user-{uuid4().hex[:8]}@example.com",
        display_name="Recovery User",
        hashed_password=hash_password(password, _password_hasher) if password else None,
        password_state="active" if password else "unset",
        is_active=is_active,
        provisioned_by=provisioned_by,
        email_verified_at=datetime.now(UTC) if verified else None,
    )
    if created_at is not None:
        user.created_at = created_at
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=organization.id, user_id=user.id, role=OrganizationRole.member.value
        )
    )
    await db_session.commit()
    return user


async def login(client: AsyncClient, email: str, password: str) -> Response:
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


def refresh_cookie(response: Response) -> str:
    set_cookie = response.headers.get("set-cookie") or ""
    prefix = "rudix_refresh_token="
    assert prefix in set_cookie
    return set_cookie.split(prefix, maxsplit=1)[1].split(";", maxsplit=1)[0]


def email_service(provider: CapturingProvider) -> EmailService:
    return EmailService(provider=provider)


async def mint_token(
    db_session: AsyncSession, provider: CapturingProvider, user: User, *, reset: bool = True
) -> str:
    send = recovery.send_password_reset if reset else recovery.send_verification
    outcome = await send(
        db_session, email=user.email, ip="203.0.113.5", email_service=email_service(provider)
    )
    await db_session.commit()
    assert outcome == "sent"
    return provider.last_token()


def without_request_id(body: dict[str, Any]) -> dict[str, Any]:
    error = dict(body.get("error") or {})
    error.pop("request_id", None)
    return {**body, "error": error}
