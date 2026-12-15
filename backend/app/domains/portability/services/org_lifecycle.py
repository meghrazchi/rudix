"""Organization lifecycle state (1.7.0, R17-03).

``organizations.lifecycle_state`` is read in three places only, all through this module:

- login and workspace selection skip organizations that are ``importing`` or ``import_failed``
  (``is_selectable``);
- write requests in an organization that is not ``active`` are refused with a safe error
  (``enforce_request`` from ``get_current_principal``);
- schedulers that iterate organizations add ``active_organization_filter`` / use
  ``list_active_organization_ids``.

``active`` behaves exactly as before 1.7.0. Transitions are guarded updates, so two workers
cannot both move an organization.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.organization import Organization, OrganizationLifecycleState

State = OrganizationLifecycleState

READ_ONLY_CODE = "organization_read_only"
IMPORTING_CODE = "organization_importing"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# Portability routes stay writable in every state: an owner must be able to start an export
# of a read-only organization and to release the read-only state.
# Session management (login, logout, MFA, password, sign-out-all) never touches organization
# data, so it stays available. Anchored at the start with the real API prefix.
_API_PREFIX = r"(?:/api(?:/v\d+)?)?"
EXEMPT_PATH = re.compile(rf"^{_API_PREFIX}(?:/admin/portability(?:/|$)|/auth/|/me/sign-out-all/?$)")

# state -> states it may move to
ALLOWED_TRANSITIONS: dict[State, frozenset[State]] = {
    State.active: frozenset({State.read_only}),
    State.read_only: frozenset({State.active}),
    State.importing: frozenset({State.active, State.import_failed}),
    State.import_failed: frozenset({State.importing}),
}
# States a user can log in to or switch to.
SELECTABLE_STATES = frozenset({State.active, State.read_only})


class OrganizationLifecycleError(Exception):
    """A transition was refused: the organization is missing or in another state."""


@dataclass(frozen=True, slots=True)
class WriteBlocked:
    status_code: int
    code: str
    message: str


def coerce_state(value: object) -> State:
    """The state for a stored value; anything unknown is treated as ``read_only`` (fail safe)."""
    try:
        return State(str(value))
    except ValueError:
        return State.read_only


def is_selectable(state: object) -> bool:
    """Whether login and the workspace switcher may offer an organization in ``state``."""
    return coerce_state(state) in SELECTABLE_STATES


def selectable_memberships(memberships: Collection[Any]) -> list[Any]:
    """Memberships whose loaded organization is selectable (a missing relation is kept)."""
    kept = []
    for membership in memberships:
        organization = getattr(membership, "organization", None)
        if organization is None or is_selectable(organization.lifecycle_state):
            kept.append(membership)
    return kept


def write_block_for(state: object, method: str, path: str) -> WriteBlocked | None:
    """The refusal for a request in an organization in ``state``, or None when allowed."""
    resolved = coerce_state(state)
    if resolved == State.active or method.upper() in SAFE_METHODS:
        return None
    if EXEMPT_PATH.match(path):
        return None
    if resolved == State.read_only:
        # Chat and search POSTs are blocked too: they persist messages and usage records.
        return WriteBlocked(
            403,
            READ_ONLY_CODE,
            "This organization is read-only. Changes are not allowed, including new chat "
            "questions and searches that are saved.",
        )
    return WriteBlocked(
        409,
        IMPORTING_CODE,
        "This organization is being imported. Changes are not allowed until it finishes.",
    )


def active_organization_filter() -> Any:
    """SQL clause for ``Organization`` rows that schedulers may process."""
    return Organization.lifecycle_state == State.active.value


def organization_is_active_clause(column: Any) -> Any:
    """Clause for a table with an organization id ``column``: its organization is active."""
    return column.in_(select(Organization.id).where(active_organization_filter()))


async def get_state(session: AsyncSession, organization_id: UUID) -> State | None:
    value = (
        await session.execute(
            select(Organization.lifecycle_state).where(Organization.id == organization_id)
        )
    ).scalar_one_or_none()
    return None if value is None else coerce_state(value)


async def is_active(session: AsyncSession, organization_id: UUID) -> bool:
    """Whether a long-lived connection (WebSocket) may act in the organization.

    A missing organization counts as not active; unknown stored values fail safe.
    """
    return await get_state(session, organization_id) == State.active


async def list_active_organization_ids(session: AsyncSession) -> list[UUID]:
    result = await session.execute(
        select(Organization.id).where(active_organization_filter()).order_by(Organization.id)
    )
    return list(result.scalars().all())


async def transition(
    session: AsyncSession, organization_id: UUID, *, to: State, allowed_from: Collection[State]
) -> State:
    """Move the organization to ``to`` if it is in one of ``allowed_from`` (atomic update).

    Returns the previous state. Raises ``OrganizationLifecycleError`` otherwise. The caller
    commits.
    """
    previous = await get_state(session, organization_id)
    if previous is None:
        raise OrganizationLifecycleError("organization not found")
    legal = [s for s in allowed_from if to in ALLOWED_TRANSITIONS[s]]
    if previous not in legal:
        raise OrganizationLifecycleError(f"cannot move {previous.value} to {to.value}")
    result = await session.execute(
        update(Organization)
        .where(
            Organization.id == organization_id,
            Organization.lifecycle_state == previous.value,
        )
        .values(lifecycle_state=to.value)
    )
    if getattr(result, "rowcount", 0) != 1:
        raise OrganizationLifecycleError("organization state changed concurrently")
    return previous


async def mark_import_failed(session: AsyncSession, organization_id: UUID) -> State:
    return await transition(
        session, organization_id, to=State.import_failed, allowed_from=[State.importing]
    )


async def retry_import(session: AsyncSession, organization_id: UUID) -> State:
    return await transition(
        session, organization_id, to=State.importing, allowed_from=[State.import_failed]
    )


async def complete_import(session: AsyncSession, organization_id: UUID) -> State:
    return await transition(
        session, organization_id, to=State.active, allowed_from=[State.importing]
    )


async def set_read_only(session: AsyncSession, organization_id: UUID) -> State:
    return await transition(
        session, organization_id, to=State.read_only, allowed_from=[State.active]
    )


async def release_read_only(session: AsyncSession, organization_id: UUID) -> State:
    return await transition(
        session, organization_id, to=State.active, allowed_from=[State.read_only]
    )


def new_import_organization_state() -> str:
    """The state an importer gives the organization it creates (it becomes active at the end)."""
    return State.importing.value


async def enforce_request(
    session: AsyncSession, organization_id: UUID, *, method: str, path: str
) -> WriteBlocked | None:
    """Look up the state only for requests that could be blocked (one query, writes only)."""
    if method.upper() in SAFE_METHODS or EXEMPT_PATH.match(path):
        return None
    state = await get_state(session, organization_id)
    if state is None:
        return None
    return write_block_for(state, method, path)
