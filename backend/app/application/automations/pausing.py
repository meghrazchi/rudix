"""Pause an automation, say why, and tell its owner (AU-03)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.automations.services.owner import load_owner
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.models.automation import Automation, AutomationStatus
from app.models.enums import NotificationEventType, NotificationSeverity

PAUSED_BY_USER = "paused_by_user"
# Pauses the person did or already knows about: no notice.
_SILENT = frozenset({PAUSED_BY_USER, "owner_left", "owner_not_allowed"})
# One plain reason per code; the pages translate the code themselves.
_REASONS: dict[str, str] = {
    "failing": "It failed several times in a row.",
    "ended": "Its end date has passed.",
    "place_not_readable": "You can no longer open the chosen sources.",
    "source_removed": "The chosen source was removed.",
    "recipe_not_allowed": "Your role does not allow it any more.",
    "paused_by_admin": "An admin paused it.",
    "settings_invalid": "Its settings need a look after an update.",
}

_audit = AuditLogService()
_notifications = NotificationRepository()
logger = get_logger("automations.pausing")


async def pause(
    session: AsyncSession,
    automation: Automation,
    *,
    reason: str,
    now: datetime,
    actor_id: UUID | None = None,
    request_id: str | None = None,
) -> bool:
    """Pause in the caller's transaction. ``False`` when it is not active."""
    if automation.status != AutomationStatus.active.value:
        return False
    automation.status = AutomationStatus.paused.value
    automation.pause_reason, automation.paused_at = reason, now
    automation.next_run_at = None
    await session.flush()
    await _audit.record(
        session,
        organization_id=automation.organization_id,
        user_id=actor_id,
        action="automation.paused",
        resource_type="automation",
        resource_id=automation.id,
        request_id=request_id,
        metadata={"reason": reason, "recipe": automation.recipe_key},
    )
    if reason not in _SILENT:
        owner = await load_owner(
            session, organization_id=automation.organization_id, owner_id=automation.owner_id
        )
        if owner is not None:
            await _notifications.create_notification(
                session,
                organization_id=automation.organization_id,
                user_id=owner.user_id,
                event_type=NotificationEventType.automation_paused,
                severity=NotificationSeverity.warning,
                title=f"Paused: {automation.name}",
                message=_REASONS.get(reason, "It needs your attention."),
                href=f"/automations?automation={automation.id}",
                source_id=str(automation.id),
            )
    logger.info(
        "automations.paused",
        automation_id=str(automation.id),
        organization_id=str(automation.organization_id),
        reason=reason,
    )
    return True
