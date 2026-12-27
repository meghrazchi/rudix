"""Tells owners and admins in time that the key of a connection ends.

A key with an end cannot renew itself, so the source would stop syncing one day. Each person
gets one notice per key: a new key has an end of its own. An OAuth sign-in renews itself.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.connectors.schemas.sign_in import KEY_AUTH_TYPES
from app.domains.connectors.services.sync.notices import connection_admins
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.models.connector import ConnectorConnection
from app.models.connector_credential import ConnectorCredential
from app.models.enums import (
    ConnectorConnectionStatus,
    ConnectorCredentialStatus,
    NotificationEventType,
    NotificationSeverity,
)

_notifications = NotificationRepository()


async def notify_expiring_keys(session: AsyncSession, *, now: datetime) -> int:
    """Write the notices of all organizations in the caller's transaction; how many."""
    rows = await session.execute(
        select(ConnectorCredential, ConnectorConnection.display_name)
        .join(ConnectorConnection, ConnectorConnection.id == ConnectorCredential.connection_id)
        .where(
            ConnectorCredential.is_current.is_(True),
            ConnectorCredential.status == ConnectorCredentialStatus.active.value,
            ConnectorCredential.auth_type.in_([kind.value for kind in KEY_AUTH_TYPES]),
            ConnectorCredential.expires_at > now,
            ConnectorCredential.expires_at
            <= now + timedelta(days=settings.connector_key_expiry_notice_days),
            ConnectorConnection.status == ConnectorConnectionStatus.active.value,
        )
        .order_by(ConnectorCredential.expires_at, ConnectorCredential.id)
    )
    written = 0
    for credential, name in rows.all():
        ends = credential.expires_at
        ends = ends.astimezone(UTC) if ends.tzinfo else ends
        for user_id in await connection_admins(
            session,
            organization_id=credential.organization_id,
            source_id=str(credential.id),
            unread_only=False,
        ):
            await _notifications.create_notification(
                session,
                organization_id=credential.organization_id,
                user_id=user_id,
                event_type=NotificationEventType.connector_sync_issue,
                severity=NotificationSeverity.warning,
                title="Connector key ends soon",
                message=(
                    f"The key of '{name}' ends on {ends:%Y-%m-%d}. "
                    "Reconnect it with a new key, so that it keeps syncing."
                ),
                href=f"/connectors/{credential.connection_id}",
                source_id=str(credential.id),
            )
            written += 1
    return written
