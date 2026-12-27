"""Tell admins once a month that the budget is nearly or completely used (AU-08)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.automations.services.budget import budget_of, month_of, used_in
from app.domains.automations.services.owner import ADMIN_ROLES
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.models.automation import AutomationOrgSettings
from app.models.enums import NotificationEventType, NotificationSeverity
from app.models.organization_member import OrganizationMember
from app.models.user import User

WARN_SHARE = 0.8
_notifications = NotificationRepository()


async def warn_about_budget(
    session: AsyncSession, row: AutomationOrgSettings, *, now: datetime, reached: bool = False
) -> bool:
    """In the caller's transaction, which holds ``row``; so each step is told once."""
    budget, used = budget_of(row), used_in(row, now)
    if not reached and (budget <= 0 or used < budget * WARN_SHARE):
        return False
    step = f"{month_of(now)}:{100 if reached else 80}"
    if row.budget_warned in (step, f"{month_of(now)}:100"):
        return False
    row.budget_warned = step
    admins = await session.execute(
        select(OrganizationMember.user_id)
        .join(User, User.id == OrganizationMember.user_id)
        .where(
            OrganizationMember.organization_id == row.organization_id,
            OrganizationMember.role.in_(ADMIN_ROLES),
            User.is_active.is_(True),
        )
    )
    for user_id in admins.scalars().all():
        await _notifications.create_notification(
            session,
            organization_id=row.organization_id,
            user_id=user_id,
            event_type=NotificationEventType.quota_warning,
            severity=NotificationSeverity.warning,
            title=(
                "The monthly budget for automations is used up"
                if reached
                else "Most of the monthly budget for automations is used"
            ),
            message=(
                "Automations that use a model continue next month. You can change the budget."
                if reached
                else "At least 80 percent is used. You can change the budget."
            ),
            href="/admin/ai/automations",
        )
    return True
