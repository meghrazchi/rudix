"""Owner notification when an organization model key is rejected (1.1.0, R11-07).

Uses the F251 ``security_alert`` template (mandatory, cannot be opted out of). The message
names the provider only; never the key, its last four characters, or the provider's error.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Google Gemini",
    "rerank": "Rerank API",
}


async def owner_recipients(
    session: AsyncSession, organization_id: UUID
) -> list[tuple[UUID, str, str | None]]:
    """``(user_id, email, display_name)`` of the organization's active owners."""
    rows = await session.execute(
        select(User.id, User.email, User.display_name)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.role == OrganizationRole.owner.value,
            User.is_active.is_(True),
        )
        .order_by(User.email)
    )
    return [(row[0], row[1], row[2]) for row in rows.all()]


def send_key_rejected_alerts(
    organization_id: UUID,
    provider: str,
    recipients: list[tuple[UUID, str, str | None]],
    *,
    now: datetime | None = None,
) -> None:
    """Queue one alert per owner; ``dispatch_email`` never raises."""
    from app.workers.email_tasks import dispatch_email

    name = PROVIDER_DISPLAY_NAMES.get(provider, provider)
    moment = (now or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M")
    base_url = str(settings.frontend_base_url).rstrip("/")
    for user_id, email, display_name in recipients:
        dispatch_email(
            organization_id=str(organization_id),
            user_id=str(user_id),
            recipient_email=email,
            event_type="security_alert",
            template_name="security_alert.html",
            subject=f"Your workspace's {name} API key was rejected",
            template_context={
                "recipient_name": display_name,
                "alert_message": (
                    f"{name} rejected the API key saved for your workspace, so Rudix marked it "
                    "invalid. Model calls that need this key stop until an owner sets a new "
                    "one; they do not move to another key."
                ),
                "occurred_at": moment,
                "action_url": f"{base_url}/admin/model-keys",
            },
        )


_CHANGE_SUBJECTS: dict[str, str] = {
    "set": "An API key was added for {name} in your workspace",
    "rotated": "The {name} API key of your workspace was replaced",
    "revoked": "The {name} API key of your workspace was removed",
}


def send_key_changed_alerts(
    organization_id: UUID,
    provider: str,
    change: str,
    recipients: list[tuple[UUID, str, str | None]],
    *,
    now: datetime | None = None,
) -> None:
    """Tell every owner that a key was set, rotated, or removed (R11-09), so a change made
    from a stolen session is noticed. Names the provider only; ``dispatch_email`` never
    raises."""
    from app.workers.email_tasks import dispatch_email

    name = PROVIDER_DISPLAY_NAMES.get(provider, provider)
    moment = (now or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M")
    base_url = str(settings.frontend_base_url).rstrip("/")
    subject = _CHANGE_SUBJECTS[change].format(name=name)
    for user_id, email, display_name in recipients:
        dispatch_email(
            organization_id=str(organization_id),
            user_id=str(user_id),
            recipient_email=email,
            event_type="security_alert",
            template_name="security_alert.html",
            subject=subject,
            template_context={
                "recipient_name": display_name,
                "alert_message": (
                    f"{subject}. If you did not expect this change, review your workspace's "
                    "model keys and sign out of other sessions."
                ),
                "occurred_at": moment,
                "action_url": f"{base_url}/admin/model-keys",
            },
        )
