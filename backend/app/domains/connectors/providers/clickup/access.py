"""ClickUp privacy and people to ``ItemAccess``. Pure functions.

A task that is not private is open to the full members of the Workspace, never to guests or
limited members, so it is no public document: its readers are the group of full members, plus
whoever has an entry of their own on the task or on a place above it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

MEMBERS_PREFIX = "members:"
# Owner, admin, member; 4 is a guest.
_FULL_ROLES = frozenset({1, 2, 3})
_FULL_ROLE_KEYS = frozenset({None, "owner", "admin", "member"})


@dataclass(frozen=True)
class Person:
    id: str
    email: str | None
    # A full member opens whatever is not private; None when ClickUp does not say.
    full: bool | None


def _is_full(user: Mapping[str, Any]) -> bool | None:
    """Only a plain built-in role counts. Custom and limited roles can be narrower."""
    role = user.get("role")
    if type(role) is not int:
        return None
    return (
        role in _FULL_ROLES
        and not user.get("custom_role")
        and user.get("role_subtype") in (None, 0)
        and user.get("role_key") in _FULL_ROLE_KEYS
    )


def people(members: object) -> dict[str, Person]:
    """The people of a Workspace by id; an address only after the invitation was accepted."""
    found: dict[str, Person] = {}
    for member in members if isinstance(members, list) else []:
        user = member.get("user") if isinstance(member, dict) else None
        if not isinstance(user, dict) or type(user.get("id")) not in (int, str):
            continue
        email = user.get("email")
        usable = (
            bool(user.get("date_joined"))
            and isinstance(email, str)
            and "@" in email
            and len(email) <= 320
        )
        key = str(user["id"])
        found[key] = Person(key, str(email) if usable else None, _is_full(user))
    return found


def full_members(known: Mapping[str, Person]) -> list[AccessPrincipal] | None:
    """The people of the members group; None when no role can be read at all."""
    if not known or all(person.full is None for person in known.values()):
        return None
    return [AccessPrincipal.user(p.id, p.email) for p in known.values() if p.full]


def task_access(
    workspace: str, private: bool, reader_ids: Iterable[str], known: Mapping[str, Person]
) -> ItemAccess:
    readers = [
        AccessPrincipal.user(one, known[one].email if one in known else None) for one in reader_ids
    ]
    if not private:
        readers.append(AccessPrincipal.group(f"{MEMBERS_PREFIX}{workspace}"))
    return ItemAccess.restricted(readers)
