"""Guru permissions to ``ItemAccess``. Pure functions.

A card shared with the team is read by the groups of its collection and by the groups that
have a permission on one of its folders. A private card is read by its author and the people
it is shared with, as far as they can also open the collection. A public link never widens.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

_VIEW = "COLLECTION_VIEW"
_ROLES = frozenset({"ADMIN", "AUTHOR", "MEMBER", "COLL_ADMIN"})
TEAM_SHARES = frozenset({"TEAM", "PUBLIC"})
PRIVATE = "PRIVATE"


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _rows(value: object) -> list[Mapping[str, Any]]:
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, list) else []


def _group_id(value: object) -> str | None:
    return value if isinstance(value, str) and 0 < len(value.strip()) <= 255 else None


def collection_groups(rows: Iterable[Mapping[str, Any]]) -> frozenset[str]:
    """The groups whose role lets them read the collection."""
    found: set[str] = set()
    for row in rows:
        permissions = _mapping(row.get("objectRole")).get("permissions")
        if isinstance(permissions, list) and permissions:
            reads = _VIEW in permissions
        else:
            reads = row.get("role") in _ROLES
        group = _group_id(row.get("groupId") or _mapping(row.get("group")).get("id"))
        if reads and group:
            found.add(group)
    return frozenset(found)


def folder_groups(effective: Mapping[str, Any]) -> frozenset[str]:
    """The groups with a permission on the folder or on a folder above it."""
    found: set[str] = set()
    for folder in _rows(effective.get("boardPermissions")):
        for permission in _rows(folder.get("permissions")):
            group = _group_id(_mapping(permission.get("group")).get("id"))
            if permission.get("role") in _ROLES and group:
                found.add(group)
    return frozenset(found)


def address(user: object) -> str | None:
    value = _mapping(user).get("email")
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 255:
        return None
    return value.strip().lower()


def person(user: object) -> AccessPrincipal | None:
    """A member who accepted the invitation; others have no proven address."""
    data = _mapping(user)
    email = address(data)
    if email is None or data.get("status") != "ACTIVE" or data.get("userType") == "KNOWLEDGE_AGENT":
        return None
    return AccessPrincipal.user(email, email)


def team_access(collection: Collection[str], folders: Collection[str]) -> ItemAccess:
    groups = {*collection, *folders}
    if not groups:
        return ItemAccess.unknown()
    return ItemAccess.restricted(AccessPrincipal.group(group) for group in groups)


def shared_with(card: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """Addresses and group ids a private card is for, the author included."""
    people: set[str] = set()
    groups: set[str] = set()
    if author := address(card.get("originalOwner") or card.get("owner")):
        people.add(author)
    for entry in _rows(card.get("collaborators")):
        if entry.get("removed"):
            continue
        if entry.get("type") == "user":
            found = address(entry.get("user")) or str(entry.get("id") or "").strip().lower()
            people.add(found)
        elif entry.get("type") == "user-group":
            group = _group_id(_mapping(entry.get("userGroup")).get("id") or entry.get("id"))
            if group:
                groups.add(group)
    return people, groups
