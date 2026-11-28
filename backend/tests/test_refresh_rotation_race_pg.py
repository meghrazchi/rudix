"""Two concurrent refreshes with one token: one rotation, one reuse (PostgreSQL, B2-02).

Both requests read the session row before either rotates it. The rotation is a conditional
update (``revoked_at IS NULL``), so under PostgreSQL the second one waits for the first
commit and then matches no row. It used to ignore that and issue a second child session
from the same token; it now answers ``403 Refresh token reuse detected`` and revokes every
session of the user, like a sequential reuse. Each request runs in its own session and
connection with real commits, like the API does.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.factory import get_auth_provider
from app.auth.session_repository import AuthSessionRepository
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.main import app
from app.models.auth_session import AuthRefreshSession
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User
from tests.mfa_support import seed_session_row

pytestmark = [pytest.mark.asyncio, pytest.mark.requires_postgres]
API = "/api/v1"


@pytest_asyncio.fixture
async def race_client(
    monkeypatch: pytest.MonkeyPatch, pg_session_factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AsyncClient]:
    for name, value in {
        "auth_provider": AuthProvider.app,
        "app_auth_secret": SecretStr("test-secret"),
        "app_auth_issuer": "rudix-test",
        "app_auth_audience": "rudix-test-audience",
        "rate_limit_enabled": False,
    }.items():
        monkeypatch.setattr(settings, name, value)
    get_auth_provider.cache_clear()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def _seed(factory: async_sessionmaker[AsyncSession]) -> tuple[UUID, UUID, str]:
    async with factory() as session:
        org = Organization(name="Refresh race", slug=f"refresh-race-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        user = User(
            organization_id=org.id,
            external_auth_id=f"refresh-race-{uuid4().hex[:8]}",
            email=f"race-{uuid4().hex[:8]}@refresh-race.example",
        )
        session.add(user)
        await session.flush()
        session.add(
            OrganizationMember(
                organization_id=org.id, user_id=user.id, role=OrganizationRole.member.value
            )
        )
        await session.commit()
        _, refresh = await seed_session_row(session, user, org.id)
        return org.id, user.id, refresh


async def _cleanup(factory: async_sessionmaker[AsyncSession], org_id: UUID) -> None:
    async with factory() as session:
        await session.execute(delete(AuditLog).where(AuditLog.organization_id == org_id))
        await session.execute(
            delete(AuthRefreshSession).where(AuthRefreshSession.organization_id == org_id)
        )
        await session.execute(
            delete(OrganizationMember).where(OrganizationMember.organization_id == org_id)
        )
        await session.execute(delete(User).where(User.organization_id == org_id))
        await session.execute(delete(Organization).where(Organization.id == org_id))
        await session.commit()


def _hold_before_rotation(monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
    """Let every request read the session row before any of them rotates it."""
    original = AuthSessionRepository.update_last_used
    arrived = 0
    everyone = asyncio.Event()

    async def _held(self: AuthSessionRepository, session: AsyncSession, **kwargs: Any) -> int:
        nonlocal arrived
        arrived += 1
        if arrived >= parties:
            everyone.set()
        await asyncio.wait_for(everyone.wait(), timeout=10)
        return await original(self, session, **kwargs)

    monkeypatch.setattr(AuthSessionRepository, "update_last_used", _held)


async def test_concurrent_refreshes_with_one_token_answer_one_reuse(
    race_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org_id, user_id, refresh = await _seed(pg_session_factory)
    try:
        _hold_before_rotation(monkeypatch, parties=2)
        responses = await asyncio.gather(
            *(
                race_client.post(f"{API}/auth/token/refresh", json={"refresh_token": refresh})
                for _ in range(2)
            )
        )
        statuses = sorted(response.status_code for response in responses)
        assert statuses == [200, 403], [r.text for r in responses]
        reuse = next(r for r in responses if r.status_code == 403)
        assert "reuse" in reuse.text.lower()
        async with pg_session_factory() as session:
            rows = (
                (
                    await session.execute(
                        select(AuthRefreshSession).where(AuthRefreshSession.user_id == user_id)
                    )
                )
                .scalars()
                .all()
            )
            # The winner's child session is revoked too: no session survives the reuse.
            assert rows and all(row.revoked_at is not None for row in rows)
            audits = (
                (
                    await session.execute(
                        select(AuditLog.action).where(AuditLog.organization_id == org_id)
                    )
                )
                .scalars()
                .all()
            )
            assert "auth.token.reuse_detected" in audits
    finally:
        await _cleanup(pg_session_factory, org_id)
