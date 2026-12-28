from __future__ import annotations

from uuid import UUID

from sqlalchemy import ColumnElement, Select, and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.domains.team.services.team_service import INVITED_SUBJECT_PREFIX
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User

STATUS_FILTERS = frozenset({"active", "invited", "disabled"})


def member_status() -> ColumnElement[str]:
    """``TeamService.resolve_member_status`` in SQL, for queries that join ``users``."""
    never_signed_in = and_(
        User.external_auth_id.startswith(INVITED_SUBJECT_PREFIX, autoescape=True),
        User.hashed_password.is_(None),
        User.email_verified_at.is_(None),
    )
    return case(
        (User.is_active.is_(False), "disabled"), (never_signed_in, "invited"), else_="active"
    )


def _filtered[T: tuple[object, ...]](
    statement: Select[T],
    *,
    organization_id: UUID,
    search: str | None,
    role: str | None,
    status: str | None,
) -> Select[T]:
    statement = statement.join(User, OrganizationMember.user_id == User.id).where(
        OrganizationMember.organization_id == organization_id
    )
    if search:
        term = f"%{search.strip()}%"
        statement = statement.where(or_(User.email.ilike(term), User.display_name.ilike(term)))
    if role:
        statement = statement.where(OrganizationMember.role == role)
    if status in STATUS_FILTERS:
        statement = statement.where(member_status() == status)
    return statement


class TeamRepository:
    async def list_members(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        limit: int,
        offset: int,
        search: str | None = None,
        role: str | None = None,
        status: str | None = None,
    ) -> list[OrganizationMember]:
        statement = _filtered(
            select(OrganizationMember),
            organization_id=organization_id,
            search=search,
            role=role,
            status=status,
        )
        result = await session.execute(
            statement.options(selectinload(OrganizationMember.user))
            .order_by(OrganizationMember.created_at.asc(), OrganizationMember.id.asc())
            .offset(offset)
            .limit(limit)
        )
        return list(result.scalars().all())

    async def count_members(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        search: str | None = None,
        role: str | None = None,
        status: str | None = None,
    ) -> int:
        statement = _filtered(
            select(func.count(OrganizationMember.id)),
            organization_id=organization_id,
            search=search,
            role=role,
            status=status,
        )
        return int((await session.execute(statement)).scalar_one())

    async def has_other_active_owner(
        self, session: AsyncSession, *, organization_id: UUID, user_id: UUID
    ) -> bool:
        """True when an owner other than ``user_id`` can still sign in and act.

        Locks the owners' accounts until the transaction ends, so of two owners who are switched
        off at the same time the second request sees the first one.
        """
        owners = await session.execute(
            select(User.id)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.role == OrganizationRole.owner.value,
                member_status() == "active",
            )
            .order_by(User.id)
            .with_for_update(of=User)
        )
        return any(owner_id != user_id for owner_id in owners.scalars())

    async def get_member(
        self,
        session: AsyncSession,
        *,
        member_id: UUID,
        organization_id: UUID,
    ) -> OrganizationMember | None:
        result = await session.execute(
            select(OrganizationMember)
            .where(
                OrganizationMember.id == member_id,
                OrganizationMember.organization_id == organization_id,
            )
            .options(selectinload(OrganizationMember.user))
        )
        return result.scalar_one_or_none()

    async def get_member_for_user(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
    ) -> OrganizationMember | None:
        result = await session.execute(
            select(OrganizationMember)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user_id,
            )
            .options(selectinload(OrganizationMember.user))
        )
        return result.scalar_one_or_none()

    async def get_user_by_email(self, session: AsyncSession, *, email: str) -> User | None:
        result = await session.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

    async def create_user(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        external_auth_id: str,
        email: str,
        display_name: str,
    ) -> User:
        user = User(
            organization_id=organization_id,
            external_auth_id=external_auth_id,
            email=email,
            display_name=display_name,
        )
        session.add(user)
        await session.flush()
        return user

    async def create_member(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        role: str,
    ) -> OrganizationMember:
        member = OrganizationMember(
            organization_id=organization_id,
            user_id=user_id,
            role=role,
        )
        session.add(member)
        await session.flush()
        return member

    async def delete_member(self, session: AsyncSession, *, member: OrganizationMember) -> None:
        await session.delete(member)
        await session.flush()
