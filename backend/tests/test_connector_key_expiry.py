"""Owners and admins hear about a key that ends, once per key, and before it does."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.schemas.credentials import (
    ApiTokenCredentialPayload,
    OAuthCredentialPayload,
)
from app.domains.connectors.services.credential_vault import ConnectorCredentialVault
from app.domains.connectors.services.key_sign_in import KeySignInService
from app.domains.connectors.services.provider_adapter import default_sync_adapter_registry
from app.domains.connectors.services.setup import ConnectorSetupService
from app.domains.connectors.services.sync.expiry import notify_expiring_keys
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.models.connector import ConnectorConnection
from app.models.connector_credential import ConnectorCredential
from app.models.notification import Notification
from tests.connector_sync_support import Tenant, seed_tenant

pytestmark = pytest.mark.both_dialects

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
KEY = ApiTokenCredentialPayload(api_token="placeholder-key")


async def _store(
    db: AsyncSession, tenant: Tenant, ends: datetime | None, payload: Any = KEY
) -> ConnectorCredential:
    connection = await db.get(ConnectorConnection, tenant.connection_id)
    assert connection is not None
    return await ConnectorCredentialVault().store(
        db, connection=connection, payload=payload, expires_at=ends
    )


async def _notices(db: AsyncSession, tenant: Tenant) -> list[Notification]:
    rows = await db.scalars(
        select(Notification).where(Notification.organization_id == tenant.org_id)
    )
    return list(rows)


async def test_one_notice_per_key_also_after_it_was_read(db_session: AsyncSession) -> None:
    tenant, other = await seed_tenant(db_session), await seed_tenant(db_session)
    first = await _store(db_session, tenant, NOW + timedelta(days=2))
    assert await notify_expiring_keys(db_session, now=NOW) == 1
    [notice] = await _notices(db_session, tenant)
    assert (notice.user_id, notice.source_id) == (tenant.user_id, str(first.id))
    assert notice.href == f"/connectors/{tenant.connection_id}"
    assert "2026-12-29" in (notice.message or "")
    assert "placeholder" not in f"{notice.title} {notice.message}"
    assert await _notices(db_session, other) == []

    await db_session.execute(update(Notification).values(is_read=True))
    assert await notify_expiring_keys(db_session, now=NOW + timedelta(days=1)) == 0
    # A new key: the old one is of no interest, and the new one has its own notice.
    await _store(db_session, tenant, NOW + timedelta(days=9))
    assert await notify_expiring_keys(db_session, now=NOW + timedelta(days=1)) == 0
    assert await notify_expiring_keys(db_session, now=NOW + timedelta(days=7)) == 1


@pytest.mark.parametrize("ends", [None, NOW - timedelta(hours=1), NOW + timedelta(days=4)])
async def test_no_notice_without_a_near_end(db_session: AsyncSession, ends: Any) -> None:
    await _store(db_session, await seed_tenant(db_session), ends)
    assert await notify_expiring_keys(db_session, now=NOW) == 0


async def test_no_notice_for_oauth_or_a_closed_connection(db_session: AsyncSession) -> None:
    soon = NOW + timedelta(hours=1)
    oauth = OAuthCredentialPayload(access_token="placeholder", expires_at=soon)
    await _store(db_session, await seed_tenant(db_session), soon, oauth)
    closed = await seed_tenant(db_session)
    await _store(db_session, closed, soon)
    await db_session.execute(
        update(ConnectorConnection)
        .where(ConnectorConnection.id == closed.connection_id)
        .values(status="disabled")
    )
    assert await notify_expiring_keys(db_session, now=NOW) == 0


async def test_the_adapter_tells_when_a_new_key_ends(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await seed_tenant(db_session)
    adapter = default_sync_adapter_registry.require("amazon_s3")
    seen: list[dict[str, Any]] = []

    def ends(credential: dict[str, Any]) -> datetime:
        seen.append(credential)
        return NOW

    async def accepted(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(adapter, "key_expires_at", ends)
    monkeypatch.setattr(KeySignInService, "_try", accepted)
    fields = {
        "access_key_id": "PLACEHOLDERKEYID",
        "secret_access_key": "placeholder-secret",
        "region": "eu-central-1",
        "bucket": "example-bucket",
    }
    connection = await KeySignInService(
        setup=ConnectorSetupService(), planner=ConnectorSyncEngine().planner
    ).connect(
        db_session,
        organization_id=tenant.org_id,
        user_id=tenant.user_id,
        provider_key="amazon_s3",
        credentials={name: SecretStr(value) for name, value in fields.items()},
        config={},
    )
    row = await db_session.scalar(
        select(ConnectorCredential).where(ConnectorCredential.connection_id == connection.id)
    )
    assert row is not None and row.expires_at is not None
    assert row.expires_at.replace(tzinfo=UTC) == NOW
    assert seen[0]["service_account_json"]["bucket"] == "example-bucket"
