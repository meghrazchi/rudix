"""Which roles a principal may give, and which members a principal may act on.

Owners and administrators manage the team: they may give every role that can be given (never
``owner``, which no request accepts). Anybody else who holds ``team:manage`` through a custom role
may only give a role whose permissions they have themselves.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.permission_service import PermissionService
from app.core.logging import get_logger
from app.domains.roles.repositories.roles import RolesRepository
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember

ROLE_NOT_GRANTABLE = "role_not_grantable"
MEMBER_NOT_MANAGEABLE = "member_not_manageable"
_TEAM_ROLES = frozenset({OrganizationRole.owner.value, OrganizationRole.admin.value})

_logger = get_logger("events.team")
_permissions = PermissionService()
_roles = RolesRepository()


def _refused(code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail={"code": code, "message": message}
    )


async def _own_permissions(
    db_session: AsyncSession, principal: AuthenticatedPrincipal, organization_id: UUID
) -> frozenset[str]:
    custom_role_id = await db_session.scalar(
        select(OrganizationMember.custom_role_id).where(
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.user_id == UUID(principal.user_id),
        )
    )
    return await _permissions.get_user_permissions(
        db_session,
        roles=principal.roles,
        custom_role_id=custom_role_id,
        organization_id=organization_id,
    )


async def ensure_may_grant(
    db_session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    role: str | None,
    custom_role_id: UUID | None = None,
) -> None:
    """404 for a custom role of another organization, 403 ``role_not_grantable`` when refused."""
    if (
        custom_role_id is not None
        and await _roles.get_custom_role(
            db_session, role_id=custom_role_id, organization_id=organization_id
        )
        is None
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Custom role not found")
    if _TEAM_ROLES.intersection(principal.roles):
        return
    given = await _permissions.get_user_permissions(
        db_session,
        roles=[role] if role else [],
        custom_role_id=custom_role_id,
        organization_id=organization_id,
    )
    if given <= await _own_permissions(db_session, principal, organization_id):
        return
    _logger.warning(
        "team.member.role_grant.refused",
        organization_id=str(organization_id),
        user_id=principal.user_id,
        role=role,
        custom_role_id=str(custom_role_id) if custom_role_id else None,
        status_code=status.HTTP_403_FORBIDDEN,
    )
    raise _refused(
        ROLE_NOT_GRANTABLE, "You can only give a role whose permissions you have yourself."
    )


async def ensure_may_act_on(
    db_session: AsyncSession, *, principal: AuthenticatedPrincipal, member: OrganizationMember
) -> None:
    """403 ``member_not_manageable`` when ``member`` may do more than ``principal``.

    Owners act on everybody, administrators on everybody but owners (so also on billing and
    security administrators), and anybody else on people within their own permissions.
    """
    if OrganizationRole.owner.value in principal.roles:
        return
    if OrganizationRole.admin.value in principal.roles:
        allowed = member.role != OrganizationRole.owner.value
    else:
        theirs = await _permissions.get_user_permissions(
            db_session,
            roles=[member.role],
            custom_role_id=member.custom_role_id,
            organization_id=member.organization_id,
        )
        allowed = theirs <= await _own_permissions(db_session, principal, member.organization_id)
    if allowed:
        return
    _logger.warning(
        "team.member.action.refused",
        organization_id=str(member.organization_id),
        user_id=principal.user_id,
        member_id=str(member.id),
        reason=MEMBER_NOT_MANAGEABLE,
        status_code=status.HTTP_403_FORBIDDEN,
    )
    raise _refused(
        MEMBER_NOT_MANAGEABLE,
        "This member has more permissions than you. Ask an owner of the organization.",
    )
