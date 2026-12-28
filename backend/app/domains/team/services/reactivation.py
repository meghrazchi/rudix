"""Activate a deactivated member's account again."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.foreign_identity import refuse_foreign_reactivation
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.email.account.queue import queue_account_email
from app.domains.quota.schemas.quota_schemas import QuotaType
from app.domains.quota.services.plan_enforcement_service import plan_enforcement_service
from app.models.organization_member import OrganizationMember
from app.models.user import User

_audit = AuditLogService()


async def reactivate_member(
    db_session: AsyncSession,
    *,
    member: OrganizationMember,
    user: User,
    actor_user_id: UUID,
    request_id: str | None,
) -> bool:
    """True when the account was inactive and is active now. The caller commits.

    ``users.is_active`` counts for every organization of the user, so only the home
    organization may set it. The password, the sessions that ended, and paused automations stay
    as they are.
    """
    organization_id = member.organization_id
    await refuse_foreign_reactivation(
        db_session,
        user=user,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        member_id=member.id,
        request_id=request_id,
    )
    if user.is_active:
        return False
    # A deactivated member keeps the seat, so nothing is added: this refuses only when the
    # organization is over its limit already, for example after a change to a smaller plan.
    seats = await db_session.scalar(
        select(func.count())
        .select_from(OrganizationMember)
        .where(OrganizationMember.organization_id == organization_id)
    )
    await plan_enforcement_service.ensure_within_limit(
        db_session,
        organization_id=organization_id,
        quota_type=QuotaType.seats,
        requested_amount=0,
        current_value_override=int(seats or 0),
        resource="team seats",
        guidance="Remove a member or upgrade your plan.",
    )
    # Of two requests at the same time the second waits here, and then finds nothing to do.
    already_active = await db_session.scalar(
        select(User.is_active).where(User.id == user.id).with_for_update()
    )
    if already_active:
        return False
    user.is_active = True
    await db_session.flush()
    await _audit.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action="team.member.reactivated",
        resource_type="organization_member",
        resource_id=member.id,
        request_id=request_id,
        metadata={"status_code": 200},
    )
    await queue_account_email(
        db_session,
        "account_reactivated",
        organization_id=organization_id,
        user_id=user.id,
        actor_id=actor_user_id,
    )
    return True
