"""The owner of an automation, read from the database at every step (plan, 7.1).

A run has no token and trusts no saved role. Service accounts and API keys have no row in
``organization_members`` of their own and can never own an automation.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User

AUTOMATION_AUTH_PROVIDER = "automation"
# Who may use chat (``CHAT_ROLES`` of the chat routes).
OWNER_ROLES: tuple[str, ...] = (
    OrganizationRole.owner.value,
    OrganizationRole.admin.value,
    OrganizationRole.member.value,
    OrganizationRole.viewer.value,
)
ADMIN_ROLES = frozenset({OrganizationRole.owner.value, OrganizationRole.admin.value})


@dataclass(frozen=True)
class Owner:
    user_id: UUID
    email: str
    role: str
    principal: AuthenticatedPrincipal


async def load_owner(
    session: AsyncSession, *, organization_id: UUID, owner_id: UUID | None
) -> Owner | None:
    """The owner as they are now; ``None`` when they are gone, inactive, or may not chat."""
    if owner_id is None:
        return None
    row = (
        await session.execute(
            select(User.is_active, User.email, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(User.id == owner_id, OrganizationMember.organization_id == organization_id)
        )
    ).one_or_none()
    role = str(row.role or "").strip().lower() if row is not None else ""
    if row is None or not row.is_active or role not in OWNER_ROLES:
        return None
    return Owner(
        user_id=owner_id,
        email=str(row.email or ""),
        role=role,
        principal=AuthenticatedPrincipal(
            user_id=str(owner_id),
            organization_id=str(organization_id),
            email=row.email,
            roles=[role],
            auth_provider=AUTOMATION_AUTH_PROVIDER,
        ),
    )
