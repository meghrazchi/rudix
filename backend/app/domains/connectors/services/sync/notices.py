"""In-app notice for a connection whose sync failed.

It goes to the people who can repair the connection: the organization's active owners and
admins, the roles the connector routes ask for. A person has at most one unread notice per
connection, so a connection that fails on every scheduled sync does not fill the list; once
it is read, the next failure writes a new one. The text names the connection only, never the
provider's error.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.models.connector import ConnectorConnection
from app.models.enums import NotificationEventType, NotificationSeverity, OrganizationRole
from app.models.notification import Notification
from app.models.organization_member import OrganizationMember
from app.models.user import User

_ROLES = (OrganizationRole.owner.value, OrganizationRole.admin.value)
_notifications = NotificationRepository()
_logger = get_logger("connectors.sync_engine")


async def connection_admins(
    session: AsyncSession, *, organization_id: UUID, source_id: str, unread_only: bool = True
) -> list[UUID]:
    """Active owners and admins without an (unread) notice about ``source_id``."""
    informed = select(Notification.user_id).where(
        Notification.organization_id == organization_id,
        Notification.event_type == NotificationEventType.connector_sync_issue.value,
        Notification.source_id == source_id,
    )
    if unread_only:
        informed = informed.where(Notification.is_read.is_(False))
    rows = await session.execute(
        select(User.id)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.role.in_(_ROLES),
            User.is_active.is_(True),
            User.id.not_in(informed),
        )
        .order_by(User.id)
    )
    return list(rows.scalars().all())


async def notify_sync_issue(
    session: AsyncSession, *, organization_id: UUID, connection_id: UUID
) -> int:
    """Write the notices in the caller's transaction; the number written.

    A failure here never stops the sync from being recorded as failed.
    """
    try:
        async with session.begin_nested():
            # The row lock makes two failing syncs of one connection take turns.
            name = await session.scalar(
                select(ConnectorConnection.display_name)
                .where(
                    ConnectorConnection.id == connection_id,
                    ConnectorConnection.organization_id == organization_id,
                )
                .with_for_update()
            )
            if name is None:
                return 0
            recipients = await connection_admins(
                session, organization_id=organization_id, source_id=str(connection_id)
            )
            for user_id in recipients:
                await _notifications.create_notification(
                    session,
                    organization_id=organization_id,
                    user_id=user_id,
                    event_type=NotificationEventType.connector_sync_issue,
                    severity=NotificationSeverity.warning,
                    title="Connector sync failed",
                    message=f"The last sync of '{name}' failed. Open the connection for details.",
                    href=f"/connectors/{connection_id}",
                    source_id=str(connection_id),
                )
            return len(recipients)
    except Exception as exc:
        _logger.warning(
            "connector.sync.notice_failed",
            organization_id=str(organization_id),
            connection_id=str(connection_id),
            error=exc.__class__.__name__,
        )
        return 0
