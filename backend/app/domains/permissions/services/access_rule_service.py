"""Saving access rules, and saying honestly which saved rules have an effect."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.access_rules import (
    FULL_ACCESS_ROLES,
    RULE_ROLES,
    normal_id,
    not_expired,
    rule_person_ids,
    rule_role,
    supported_actions,
)
from app.auth.policy_engine import RuleEffect
from app.domains.permissions.schemas.permissions import CreateResourceAccessRequest, NotApplied
from app.models.authorization import ResourceAccessGrant
from app.models.collection import Collection
from app.models.connector import ConnectorConnection
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.organization_member import OrganizationMember
from app.models.user import User


@dataclass(frozen=True)
class RuleState:
    reason: NotApplied | None = None
    in_force: bool = True  # active and not expired
    user_id: UUID | None = None
    person: str | None = None  # email address, for display to administrators
    role: str | None = None

    @property
    def applies(self) -> bool:
        return self.in_force and self.reason is None


class RuleRefused(Exception):
    def __init__(self, message: str, *, not_found: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.not_found = not_found


@dataclass(frozen=True)
class RuleTarget:
    """The checked and normalized fields of a new rule."""

    principal_value: str
    user_id: UUID | None
    role_name: str | None
    resource_id: str | None
    expires_at: datetime | None


def effect_of(row: Any) -> RuleEffect:
    return RuleEffect.allow if isinstance(row, ResourceAccessGrant) else RuleEffect.deny


def _shape_problem(effect: RuleEffect, resource_type: str, action: str) -> NotApplied | None:
    actions = supported_actions(effect, resource_type)
    if not actions:
        return NotApplied.resource_not_supported
    return None if action in actions else NotApplied.action_not_supported


async def rule_states(
    session: AsyncSession, *, organization_id: UUID, rows: Sequence[Any]
) -> dict[UUID, RuleState]:
    """``{rule id: state}`` for stored allow and block rules, in at most two queries."""
    people = await rule_person_ids(session, rows)
    members: dict[str, tuple[str, str]] = {}
    if people:
        found = await session.execute(
            select(User.id, User.email, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(
                OrganizationMember.organization_id == organization_id,
                User.id.in_({UUID(person) for person in people.values()}),
            )
        )
        members = {str(user_id): (email, role) for user_id, email, role in found}

    now = datetime.now(tz=UTC)
    states: dict[UUID, RuleState] = {}
    for row in rows:
        in_force = row.status == "active" and not_expired(row.expires_at, now)
        shape = _shape_problem(effect_of(row), row.resource_type, row.action)
        role = rule_role(row)
        if row.principal_type == "user":
            person = people.get(row.id)
            member = members.get(person) if person is not None else None
            if person is None or member is None:
                states[row.id] = RuleState(NotApplied.person_not_found, in_force)
                continue
            full = NotApplied.full_access if member[1] in FULL_ACCESS_ROLES else None
            states[row.id] = RuleState(shape or full, in_force, UUID(person), *member)
        elif role is None:
            states[row.id] = RuleState(NotApplied.principal_not_supported, in_force)
        elif role not in RULE_ROLES:
            states[row.id] = RuleState(NotApplied.role_not_found, in_force)
        else:
            full = NotApplied.full_access if role in FULL_ACCESS_ROLES else None
            states[row.id] = RuleState(shape or full, in_force, role=role)
    return states


async def _resolve_person(session: AsyncSession, organization_id: UUID, value: str) -> UUID:
    try:
        named = User.id == UUID(value)
    except ValueError:
        named = func.lower(User.email) == value.lower()
    row = (
        await session.execute(
            select(User.id, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(OrganizationMember.organization_id == organization_id, named)
        )
    ).first()
    if row is None:
        raise RuleRefused(
            "No member of this organization has this user ID or email address.", not_found=True
        )
    if row.role in FULL_ACCESS_ROLES:
        raise RuleRefused("Owners and admins always have full access, so a rule has no effect.")
    user_id: UUID = row.id
    return user_id


def _resolve_role(value: str) -> str:
    role = value.lower()
    if role in FULL_ACCESS_ROLES:
        raise RuleRefused("Owners and admins always have full access, so a rule has no effect.")
    if role not in RULE_ROLES:
        names = ", ".join(sorted(RULE_ROLES - FULL_ACCESS_ROLES))
        raise RuleRefused(f"Rules can name these roles: {names}.")
    return role


async def _resolve_resource(
    session: AsyncSession, organization_id: UUID, resource_type: str, value: str
) -> str:
    missing = RuleRefused(f"No {resource_type} with this ID was found.", not_found=True)
    try:
        resource_id = UUID(value)
    except ValueError:
        raise missing from None
    statement = {
        "document": select(Document.id).where(
            Document.id == resource_id,
            Document.organization_id == organization_id,
            Document.status != DocumentStatus.deleted.value,
        ),
        "collection": select(Collection.id).where(
            Collection.id == resource_id,
            Collection.organization_id == organization_id,
            Collection.is_archived.is_(False),
        ),
        "connector": select(ConnectorConnection.id).where(
            ConnectorConnection.id == resource_id,
            ConnectorConnection.organization_id == organization_id,
        ),
    }[resource_type]
    if await session.scalar(statement) is None:
        raise missing
    return normal_id(value)


async def check_new_rule(
    session: AsyncSession,
    *,
    organization_id: UUID,
    effect: RuleEffect,
    payload: CreateResourceAccessRequest,
) -> RuleTarget:
    """Refuse (``RuleRefused``) every rule that would be saved without having an effect."""
    if payload.principal_type in ("team", "group"):
        raise RuleRefused("Rudix has no teams or groups: choose a person or a role.")
    problem = _shape_problem(effect, payload.resource_type, payload.action)
    if problem is NotApplied.resource_not_supported:
        raise RuleRefused("Rules of this kind are not possible for this type of resource.")
    if problem is not None:
        names = ", ".join(sorted(supported_actions(effect, payload.resource_type)))
        raise RuleRefused(f"For a {payload.resource_type}, choose one of these actions: {names}.")
    if not not_expired(payload.expires_at, datetime.now(tz=UTC)):
        raise RuleRefused("The end date is in the past.")
    expires_at = payload.expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)

    value = payload.principal_value.strip()
    user_id: UUID | None = None
    role: str | None = None
    if payload.principal_type == "user":
        user_id = await _resolve_person(session, organization_id, value)
    else:
        role = _resolve_role(value)
    named = (payload.resource_id or "").strip()
    resource_id = (
        await _resolve_resource(session, organization_id, payload.resource_type, named)
        if named
        else None
    )
    return RuleTarget(
        principal_value=role or str(user_id),
        user_id=user_id,
        role_name=role,
        resource_id=resource_id,
        expires_at=expires_at,
    )


def status_filter(model: Any, status: str) -> Any:
    """Stored status, with an active rule past its end date counted as expired."""
    now = datetime.now(tz=UTC)
    if status == "active":
        return (model.status == "active") & or_(model.expires_at.is_(None), model.expires_at > now)
    if status == "expired":
        return or_(
            model.status == "expired",
            (model.status == "active") & (model.expires_at <= now),
        )
    return model.status == status
