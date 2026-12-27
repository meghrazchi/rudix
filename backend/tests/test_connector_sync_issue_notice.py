"""A failed connector sync tells the owners and admins once per connection."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.services.sync import notices, writer
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.models.connector import ConnectorConnection
from app.models.connector_sync import ConnectorSyncRun
from app.models.notification import Notification
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.connector_sync_support import Tenant, seed_tenant

pytestmark = pytest.mark.both_dialects


async def _member(db: AsyncSession, org_id: UUID, role: str, *, active: bool = True) -> UUID:
    user = User(
        organization_id=org_id,
        external_auth_id=f"notice-{uuid4()}",
        email=f"notice-{uuid4().hex[:8]}@example.test",
        is_active=active,
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org_id, user_id=user.id, role=role))
    await db.flush()
    return user.id


async def _fail(db: AsyncSession, tenant: Tenant, message: str = "token=abc refused") -> Any:
    engine = ConnectorSyncEngine()
    run = await engine.trigger_manual_sync(
        db, organization_id=tenant.org_id, connection_id=tenant.connection_id, job_id=tenant.job_id
    )
    loaded = await engine.get_sync_run(db, organization_id=tenant.org_id, run_id=run.id)
    assert loaded is not None
    result = await engine._fail_run(db, loaded, message)
    await db.commit()
    return result


async def _notices(db: AsyncSession, org_id: UUID) -> list[Notification]:
    rows = await db.execute(select(Notification).where(Notification.organization_id == org_id))
    return list(rows.scalars().all())


async def test_owners_and_admins_get_one_open_notice(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    other = await seed_tenant(db_session)
    owner = await _member(db_session, tenant.org_id, "owner")
    await _member(db_session, tenant.org_id, "member")
    await _member(db_session, tenant.org_id, "admin", active=False)

    await _fail(db_session, tenant)
    await _fail(db_session, tenant)

    rows = await _notices(db_session, tenant.org_id)
    assert {row.user_id for row in rows} == {tenant.user_id, owner}
    assert len(rows) == 2
    notice = rows[0]
    assert notice.event_type == "connector_sync_issue"
    assert notice.severity == "warning"
    assert notice.source_id == str(tenant.connection_id)
    assert notice.href == f"/connectors/{tenant.connection_id}"
    assert "Scale Connection" in (notice.message or "")
    assert "token" not in f"{notice.title} {notice.message}"
    assert await _notices(db_session, other.org_id) == []


async def test_a_read_notice_is_followed_by_a_new_one(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    await _fail(db_session, tenant)
    await db_session.execute(
        update(Notification)
        .where(Notification.organization_id == tenant.org_id)
        .values(is_read=True)
    )
    await _fail(db_session, tenant)
    assert sorted(row.is_read for row in await _notices(db_session, tenant.org_id)) == [
        False,
        True,
    ]


async def test_connections_are_counted_apart_and_a_foreign_one_is_ignored(
    db_session: AsyncSession,
) -> None:
    tenant = await seed_tenant(db_session)
    other = await seed_tenant(db_session)
    connection = await db_session.get(ConnectorConnection, tenant.connection_id)
    assert connection is not None
    second = ConnectorConnection(
        organization_id=tenant.org_id, provider_id=connection.provider_id, display_name="Second"
    )
    db_session.add(second)
    await db_session.flush()
    for connection_id in (tenant.connection_id, second.id, second.id):
        await notices.notify_sync_issue(
            db_session, organization_id=tenant.org_id, connection_id=connection_id
        )
    assert len(await _notices(db_session, tenant.org_id)) == 2
    written = await notices.notify_sync_issue(
        db_session, organization_id=tenant.org_id, connection_id=other.connection_id
    )
    assert written == 0


async def test_a_notice_that_cannot_be_written_never_hides_the_failure(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await seed_tenant(db_session)

    async def _broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("no table")

    monkeypatch.setattr(notices._notifications, "create_notification", _broken)
    result = await _fail(db_session, tenant)
    assert result.status == "failed"
    status = await db_session.scalar(
        select(ConnectorSyncRun.status).where(ConnectorSyncRun.id == result.sync_run_id)
    )
    assert status == "failed"
    assert await _notices(db_session, tenant.org_id) == []


def test_an_item_that_was_never_stored_has_no_failure_to_clear() -> None:
    writer._mark_failed(None)
    writer._clear_failed(None)
