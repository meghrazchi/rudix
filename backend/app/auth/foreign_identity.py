"""Administrator actions on identities owned by another organisation (1.0.0, B2 review, B2-13).

A Rudix identity is global and ``users.organization_id`` is its home organisation (see
:mod:`app.auth.sso_session_scope`). An administrator of another organisation the user is a
member of must not change what the identity signs in with: a password set from there replaces
the global password and would let that administrator sign in to the home organisation as the
user. With ``TEAM_RESTRICT_FOREIGN_IDENTITY_PASSWORD_SET`` (default true) only the home
organisation may set it; ``false`` keeps the 0.9.0 behaviour.
"""

from __future__ import annotations

from typing import NoReturn
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_auth import (
    TeamForeignIdentityAction,
    record_team_foreign_identity_refusal,
)
from app.domains.admin.services.audit_service import AuditLogService
from app.models.user import User

FOREIGN_IDENTITY = "foreign_identity"
_PASSWORD_MESSAGE = (
    "This member's account belongs to another organization. "
    "Only that organization can set its password."
)
_DEACTIVATE_MESSAGE = (
    "This member's account belongs to another organization. Only that organization can "
    "deactivate it. You can remove the member from your organization instead."
)
_REACTIVATE_MESSAGE = (
    "This member's account belongs to another organization. Only that organization can activate it."
)

_logger = get_logger("events.team")
_audit = AuditLogService()


def is_foreign_identity(user: User, organization_id: UUID) -> bool:
    """True when ``organization_id`` is not the identity's home (no home counts as foreign)."""
    return user.organization_id is None or user.organization_id != organization_id


async def refuse_foreign_password_set(
    db_session: AsyncSession,
    *,
    user: User,
    organization_id: UUID,
    actor_user_id: UUID | None,
    member_id: UUID,
    request_id: str | None,
) -> None:
    """Raise ``403 foreign_identity`` (audited) when ``user`` is owned by another organisation."""
    if not settings.team_restrict_foreign_identity_password_set:
        return
    if not is_foreign_identity(user, organization_id):
        return
    await _refuse(
        db_session,
        metric="set_password",
        action="team.member.password_set.refused",
        message=_PASSWORD_MESSAGE,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        member_id=member_id,
        request_id=request_id,
    )


async def refuse_foreign_deactivation(
    db_session: AsyncSession,
    *,
    user: User,
    organization_id: UUID,
    actor_user_id: UUID | None,
    member_id: UUID,
    request_id: str | None,
) -> None:
    """The same rule for switching an account off, because that counts in every organization."""
    if not is_foreign_identity(user, organization_id):
        return
    await _refuse(
        db_session,
        metric="deactivate",
        action="team.member.deactivated.refused",
        message=_DEACTIVATE_MESSAGE,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        member_id=member_id,
        request_id=request_id,
    )


async def refuse_foreign_reactivation(
    db_session: AsyncSession,
    *,
    user: User,
    organization_id: UUID,
    actor_user_id: UUID | None,
    member_id: UUID,
    request_id: str | None,
) -> None:
    """The same rule for activating an account again; it has no setting that turns it off."""
    if not is_foreign_identity(user, organization_id):
        return
    await _refuse(
        db_session,
        metric="reactivate",
        action="team.member.reactivated.refused",
        message=_REACTIVATE_MESSAGE,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        member_id=member_id,
        request_id=request_id,
    )


async def _refuse(
    db_session: AsyncSession,
    *,
    metric: TeamForeignIdentityAction,
    action: str,
    message: str,
    organization_id: UUID,
    actor_user_id: UUID | None,
    member_id: UUID,
    request_id: str | None,
) -> NoReturn:
    record_team_foreign_identity_refusal(metric)
    _logger.warning(
        action,
        organization_id=str(organization_id),
        user_id=str(actor_user_id) if actor_user_id else None,
        member_id=str(member_id),
        reason=FOREIGN_IDENTITY,
        status_code=status.HTTP_403_FORBIDDEN,
    )
    await _audit.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action=action,
        resource_type="organization_member",
        resource_id=member_id,
        request_id=request_id,
        metadata={
            "status_code": status.HTTP_403_FORBIDDEN,
            "result": "failure",
            "reason": FOREIGN_IDENTITY,
        },
    )
    await db_session.commit()
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": FOREIGN_IDENTITY, "message": message},
    )


__all__ = [
    "FOREIGN_IDENTITY",
    "is_foreign_identity",
    "refuse_foreign_deactivation",
    "refuse_foreign_password_set",
    "refuse_foreign_reactivation",
]
