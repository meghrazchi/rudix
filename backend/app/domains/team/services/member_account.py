"""Administrator actions on a member's account: switch it off, set its password.

``users.is_active`` and the password count for every organization of the user, so only the home
organization may change them, and both end every session of the account. The caller commits.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from argon2 import PasswordHasher
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.owner_changes import pause_all_of
from app.auth.foreign_identity import refuse_foreign_deactivation, refuse_foreign_password_set
from app.auth.passwords import hash_password
from app.auth.session_repository import AuthSessionRepository
from app.core.logging import get_logger
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.auth.services import password_policy
from app.domains.email.account.queue import queue_account_email
from app.domains.team.repositories.team import TeamRepository
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User

_logger = get_logger("events.team")
_audit = AuditLogService()
_sessions = AuthSessionRepository()
_team = TeamRepository()


async def _end_sessions(
    db_session: AsyncSession, *, member: OrganizationMember, actor_user_id: UUID, reason: str
) -> int:
    revoked = await _sessions.mark_user_sessions_revoked(
        db_session, user_id=member.user_id, revoked_at=datetime.now(UTC), reason=reason
    )
    _logger.info(
        "team.member.sessions.revoked",
        organization_id=str(member.organization_id),
        user_id=str(actor_user_id),
        member_id=str(member.id),
        revoked_sessions=revoked,
        reason=reason,
    )
    return revoked


async def deactivate_member(
    db_session: AsyncSession,
    *,
    member: OrganizationMember,
    user: User,
    actor_user_id: UUID,
    request_id: str | None,
) -> bool:
    """True when the account was active and is switched off now."""
    organization_id = member.organization_id
    await refuse_foreign_deactivation(
        db_session,
        user=user,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        member_id=member.id,
        request_id=request_id,
    )
    if not user.is_active:
        return False
    if member.role == OrganizationRole.owner.value and not await _team.has_other_active_owner(
        db_session, organization_id=organization_id, user_id=user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Cannot deactivate the last owner"
        )
    # Of two requests at the same time the second waits here, and then finds nothing to do.
    await db_session.refresh(user, ["is_active"], with_for_update=True)
    if not user.is_active:
        return False
    user.is_active = False
    await db_session.flush()
    revoked = await _end_sessions(
        db_session, member=member, actor_user_id=actor_user_id, reason="member_deactivated"
    )
    await pause_all_of(
        db_session, organization_id=organization_id, user_id=user.id, now=datetime.now(UTC)
    )
    await _audit.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="team.member.deactivated",
        resource_type="organization_member",
        resource_id=member.id,
        request_id=request_id,
        metadata={"status_code": status.HTTP_200_OK, "sessions_revoked": revoked},
    )
    await queue_account_email(
        db_session,
        "account_deactivated",
        organization_id=organization_id,
        user_id=user.id,
        actor_id=actor_user_id,
    )
    return True


async def set_password(
    db_session: AsyncSession,
    *,
    member: OrganizationMember,
    user: User,
    password: str,
    hasher: PasswordHasher,
    actor_user_id: UUID,
    request_id: str | None,
) -> None:
    organization_id = member.organization_id
    # 1.0.0 (B2-13): the password is global; only the identity's home organisation may set it.
    await refuse_foreign_password_set(
        db_session,
        user=user,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        member_id=member.id,
        request_id=request_id,
    )
    violations = password_policy.validate(password, email=user.email)
    if violations:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "password_policy_failed",
                "message": "The password does not meet the password policy.",
                "violations": violations,
                "policy": password_policy.policy_summary(),
            },
        )
    user.hashed_password = hash_password(password, hasher)
    user.password_state = "active"
    user.password_changed_at = datetime.now(UTC)
    user.failed_login_attempts = 0
    user.account_locked_at = None
    user.account_locked_until = None
    revoked = await _end_sessions(
        db_session, member=member, actor_user_id=actor_user_id, reason="password_set_by_admin"
    )
    await _audit.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="team.member.password_set",
        resource_type="organization_member",
        resource_id=member.id,
        request_id=request_id,
        metadata={"sessions_revoked": revoked},
    )
    await queue_account_email(
        db_session,
        "password_set_by_admin",
        organization_id=organization_id,
        user_id=user.id,
        actor_id=actor_user_id,
    )
