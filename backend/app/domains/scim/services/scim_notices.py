"""Emails about accounts that an identity provider changes through SCIM.

Off by default (``EMAIL_SCIM_ACCOUNT_NOTICES``): a sync can change many accounts at once, and
the organization usually informs its people itself. Creating a user never sends an email.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.email.account.queue import (
    queue_account_email,
    send_email_to_address,
    send_queued_emails,
)
from app.domains.email.account.texts import language_of_preferences
from app.models.org_scim_config import OrgSCIMConfig
from app.models.user import User


@dataclass(frozen=True)
class OldAddress:
    """The address an account had until now; it gets one last email."""

    organization_id: UUID
    email: str
    name: str | None
    language: str | None


async def queue_update(
    db_session: AsyncSession,
    config: OrgSCIMConfig,
    user: User,
    *,
    was_active: bool,
    old_email: str,
) -> OldAddress | None:
    """Queue what a PUT or PATCH really changed; pass the result to ``send`` after the commit."""
    if not settings.email_scim_account_notices:
        return None
    if was_active != user.is_active:
        kind = "account_reactivated" if user.is_active else "account_deactivated"
        await queue_account_email(
            db_session, kind, organization_id=config.organization_id, user_id=user.id
        )
    if user.email == old_email:
        return None
    await queue_account_email(
        db_session, "email_changed", organization_id=config.organization_id, user_id=user.id
    )
    return OldAddress(
        organization_id=config.organization_id,
        email=old_email,
        name=user.display_name,
        language=language_of_preferences(user.preferences_json),
    )


async def queue_removed(db_session: AsyncSession, config: OrgSCIMConfig, user: User) -> None:
    if settings.email_scim_account_notices:
        await queue_account_email(
            db_session, "member_removed", organization_id=config.organization_id, user_id=user.id
        )


async def send(db_session: AsyncSession, old_address: OldAddress | None) -> None:
    """After the commit; never raises."""
    if not settings.email_scim_account_notices:
        return
    await send_queued_emails(db_session)
    if old_address is not None:
        await send_email_to_address(
            "email_changed_old",
            organization_id=old_address.organization_id,
            address=old_address.email,
            name=old_address.name,
            language=old_address.language,
        )
