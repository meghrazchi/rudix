"""Two concurrent SCIM changes to one email answer one success and one 409 (PostgreSQL, 1.0.0).

Both requests pass the ``email_taken`` check before either writes; the second write then hits
the unique index on ``users.email``. It used to escape as a 500 (``IntegrityError``); it now
answers SCIM ``409`` with ``scimType: uniqueness`` in the SCIM error schema. Each request runs
in its own session and connection with real commits, like the API does.
"""

from __future__ import annotations

import asyncio
import secrets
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
from app.core.config import AuthProvider, settings
from app.db.session import get_db_session
from app.domains.scim.services.scim_service import SCIMService, _hash_token
from app.main import app
from app.models.enums import OrganizationRole
from app.models.org_scim_config import OrgSCIMConfig
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User

pytestmark = [pytest.mark.asyncio, pytest.mark.requires_postgres]
SCIM = "/api/v1/scim/v2"
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
PATCH_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:PatchOp"
ERROR_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:Error"


@pytest_asyncio.fixture
async def race_client(
    monkeypatch: pytest.MonkeyPatch, pg_session_factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[AsyncClient]:
    for name, value in {
        "auth_provider": AuthProvider.app,
        "app_auth_secret": SecretStr("test-secret-scim-race"),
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


async def _seed(
    factory: async_sessionmaker[AsyncSession], users: int
) -> tuple[UUID, str, list[UUID]]:
    token = secrets.token_hex(32)
    async with factory() as session:
        org = Organization(name="SCIM race", slug=f"scim-race-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        session.add(
            OrgSCIMConfig(
                organization_id=org.id,
                enabled=True,
                token_hash=_hash_token(token),
                token_hint=token[-4:],
            )
        )
        ids: list[UUID] = []
        for index in range(users):
            user = User(
                organization_id=org.id,
                external_auth_id=f"scim-race-{uuid4().hex[:8]}",
                email=f"race-{index}-{uuid4().hex[:8]}@scim-race.example",
                provisioned_by="scim",
            )
            session.add(user)
            await session.flush()
            session.add(
                OrganizationMember(
                    organization_id=org.id, user_id=user.id, role=OrganizationRole.member.value
                )
            )
            ids.append(user.id)
        await session.commit()
        return org.id, token, ids


async def _cleanup(factory: async_sessionmaker[AsyncSession], org_id: UUID) -> None:
    async with factory() as session:
        await session.execute(delete(AuditLog).where(AuditLog.organization_id == org_id))
        await session.execute(
            delete(OrganizationMember).where(OrganizationMember.organization_id == org_id)
        )
        await session.execute(delete(User).where(User.organization_id == org_id))
        await session.execute(delete(OrgSCIMConfig).where(OrgSCIMConfig.organization_id == org_id))
        await session.execute(delete(Organization).where(Organization.id == org_id))
        await session.commit()


def _hold_email_checks(monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
    """Let every request pass ``email_taken`` before any of them writes."""
    original = SCIMService.email_taken
    arrived = 0
    everyone = asyncio.Event()

    async def _held(self: SCIMService, db: AsyncSession, **kwargs: Any) -> bool:
        nonlocal arrived
        taken = await original(self, db, **kwargs)
        arrived += 1
        if arrived >= parties:
            everyone.set()
        await asyncio.wait_for(everyone.wait(), timeout=10)
        return taken

    monkeypatch.setattr(SCIMService, "email_taken", _held)


def _assert_one_conflict(responses: list[Any]) -> None:
    statuses = sorted(response.status_code for response in responses)
    assert statuses in ([200, 409], [201, 409]), [r.text for r in responses]
    conflict = next(r for r in responses if r.status_code == 409)
    assert conflict.headers["content-type"].startswith("application/scim+json")
    body = conflict.json()
    assert body["schemas"] == [ERROR_SCHEMA]
    assert body["status"] == "409"
    assert body["scimType"] == "uniqueness"
    assert "IntegrityError" not in conflict.text and "users_email" not in conflict.text


async def _emails(factory: async_sessionmaker[AsyncSession], ids: list[UUID]) -> list[str]:
    async with factory() as session:
        result = await session.execute(select(User.email).where(User.id.in_(ids)))
        return sorted(result.scalars().all())


async def test_concurrent_patches_to_one_email_answer_one_409(
    race_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org_id, token, ids = await _seed(pg_session_factory, users=2)
    target = f"taken-{uuid4().hex[:8]}@scim-race.example"
    try:
        _hold_email_checks(monkeypatch, parties=2)
        body = {
            "schemas": [PATCH_SCHEMA],
            "Operations": [{"op": "replace", "path": "userName", "value": target}],
        }
        responses = await asyncio.gather(
            *(
                race_client.patch(
                    f"{SCIM}/Users/{user_id}",
                    json=body,
                    headers={"Authorization": f"Bearer {token}"},
                )
                for user_id in ids
            )
        )
        _assert_one_conflict(list(responses))
        emails = await _emails(pg_session_factory, ids)
        assert emails.count(target) == 1
    finally:
        await _cleanup(pg_session_factory, org_id)


async def test_concurrent_replaces_to_one_email_answer_one_409(
    race_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org_id, token, ids = await _seed(pg_session_factory, users=2)
    target = f"taken-{uuid4().hex[:8]}@scim-race.example"
    try:
        _hold_email_checks(monkeypatch, parties=2)
        responses = await asyncio.gather(
            *(
                race_client.put(
                    f"{SCIM}/Users/{user_id}",
                    json={"schemas": [USER_SCHEMA], "userName": target, "active": True},
                    headers={"Authorization": f"Bearer {token}"},
                )
                for user_id in ids
            )
        )
        _assert_one_conflict(list(responses))
        assert (await _emails(pg_session_factory, ids)).count(target) == 1
    finally:
        await _cleanup(pg_session_factory, org_id)


async def test_concurrent_creates_of_one_email_answer_one_409(
    race_client: AsyncClient,
    pg_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org_id, token, _ = await _seed(pg_session_factory, users=0)
    target = f"new-{uuid4().hex[:8]}@scim-race.example"
    try:
        _hold_email_checks(monkeypatch, parties=2)
        responses = await asyncio.gather(
            *(
                race_client.post(
                    f"{SCIM}/Users",
                    json={
                        "schemas": [USER_SCHEMA],
                        "userName": target,
                        "externalId": f"ext-{index}",
                        "active": True,
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )
                for index in range(2)
            )
        )
        _assert_one_conflict(list(responses))
        async with pg_session_factory() as session:
            count = len((await session.execute(select(User.id).where(User.email == target))).all())
        assert count == 1
    finally:
        await _cleanup(pg_session_factory, org_id)
