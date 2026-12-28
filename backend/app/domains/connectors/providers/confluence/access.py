"""Confluence permissions to ``ItemAccess``. Pure functions.

A page is visible to people who may view its space and who pass the view restriction of the page
and of everything above it. A reader list can only add people, not intersect them. So each page
names one group of our own (``GroupRef``): the space with every restriction on the way. Its
members are worked out once per run, which also carries a change of a group or of a restriction
that is known already to all these pages without touching them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

_MAX_ID = 255
_NODE = re.compile(r"[pf]\d{1,20}")
_PERMISSION_ID = re.compile(r"[\w-]+/[\w-]+")
_VIEW_SPACE = "read/space"
# How the two lists of a space name classes of people.
_ANONYMOUS = {"anonymous", "anonymous-users"}
_LICENSED = {"all-licensed-users", "all_licensed_users_user_class"}
PAGE, FOLDER = "p", "f"


@dataclass(frozen=True)
class Audience:
    """Who a space or a restriction admits."""

    # Also people who are not signed in.
    everyone: bool = False
    # All people with access to Confluence, without guests.
    licensed: bool = False
    users: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()


def _views_space(role: Mapping[str, Any]) -> bool | None:
    """None when the permissions of the role are not told in a form that is known."""
    listed = role.get("spacePermissions")
    ids = [str(entry).lower() for entry in listed] if isinstance(listed, list) else []
    if _VIEW_SPACE in ids:
        return True
    return False if ids and all(_PERMISSION_ID.fullmatch(entry) for entry in ids) else None


def space_audience(
    permissions: Iterable[Mapping[str, Any]],
    assignments: Iterable[Mapping[str, Any]],
    roles: Iterable[Mapping[str, Any]],
) -> Audience:
    """People with the permission to view a space, by itself or as part of a role.

    Where a principal has a role that is known not to include viewing, the role counts.
    """
    allowed: set[tuple[str, str]] = set()
    for row in permissions:
        principal, operation = row.get("principal"), row.get("operation")
        if not isinstance(principal, dict) or not isinstance(operation, dict):
            continue
        if (operation.get("key"), operation.get("targetType")) == ("read", "space"):
            allowed.add(_principal(principal.get("type"), principal.get("id")))
    views = {str(role.get("id")): _views_space(role) for role in roles}
    by_role: dict[tuple[str, str], set[bool | None]] = {}
    for row in assignments:
        principal = row.get("principal")
        if isinstance(principal, dict):
            who = _principal(principal.get("principalType"), principal.get("principalId"))
            by_role.setdefault(who, set()).add(views.get(str(row.get("roleId"))))
    for who, answers in by_role.items():
        if True in answers:
            allowed.add(who)
        elif None not in answers:
            allowed.discard(who)
    return _audience(allowed)


def _principal(kind: object, value: object) -> tuple[str, str]:
    name = str(kind or "").lower()
    if name in ("user", "group"):
        return name, str(value or "")
    label = str(value or "").lower()
    if label in _ANONYMOUS:
        return "class", "anonymous"
    return "class", "licensed" if label in _LICENSED else ""


def _audience(principals: Iterable[tuple[str, str]]) -> Audience:
    known = {(kind, value) for kind, value in principals if value}
    return Audience(
        everyone=("class", "anonymous") in known,
        licensed=("class", "licensed") in known,
        users=frozenset(value for kind, value in known if kind == "user"),
        groups=frozenset(value for kind, value in known if kind == "group"),
    )


@dataclass(frozen=True)
class Restriction:
    """The view restriction of one page or folder itself, without those above it."""

    readable: bool = True
    # None: no restriction.
    audience: Audience | None = None


UNREADABLE = Restriction(readable=False)
OPEN = Restriction()


def page_restriction(entry: Mapping[str, Any]) -> Restriction:
    """From the expansion ``restrictions.read.restrictions`` of a search result."""
    found: Any = entry
    for name in ("restrictions", "read", "restrictions"):
        found = found.get(name) if isinstance(found, dict) else None
    if not isinstance(found, dict):
        return UNREADABLE
    names: dict[str, frozenset[str]] = {}
    restricted = False
    for kind, field in (("user", "accountId"), ("group", "id")):
        block = found.get(kind)
        rows = block.get("results") if isinstance(block, dict) else None
        if not isinstance(rows, list):
            return UNREADABLE
        restricted = restricted or bool(rows)
        # Of a list that was cut off the known part counts; that can only close something.
        names[kind] = frozenset(
            str(row[field]) for row in rows if isinstance(row, dict) and row.get(field)
        )
    if not restricted:
        return OPEN
    return Restriction(audience=Audience(users=names["user"], groups=names["group"]))


def folder_restriction(rows: Iterable[Mapping[str, Any]]) -> Restriction:
    """From the permissions of a folder whose state is ``VIEW_RESTRICTED``."""
    named = [
        (principal.get("principalType"), principal.get("principalId"))
        for row in rows
        if row.get("operation") == "read" and isinstance(principal := row.get("principal"), dict)
    ]
    return Restriction(
        audience=Audience(
            users=frozenset(str(value) for kind, value in named if kind == "user" and value),
            groups=frozenset(str(value) for kind, value in named if kind == "group" and value),
        )
    )


@dataclass(frozen=True)
class GroupRef:
    """The people of a space who also pass the restrictions of ``nodes``."""

    cloud_id: str
    space_id: str
    # "p" (page) or "f" (folder) and its id.
    nodes: tuple[str, ...] = ()

    def encode(self) -> str | None:
        """None when it is too long to be stored: then the page stays closed."""
        parts = [self.cloud_id, "space", self.space_id]
        if self.nodes:
            parts += ["within", ",".join(sorted(self.nodes))]
        name = ":".join(parts)
        return name if len(name) <= _MAX_ID else None

    @classmethod
    def decode(cls, group_id: str) -> GroupRef | None:
        parts = group_id.split(":")
        if len(parts) not in (3, 5) or parts[1] != "space" or not parts[2].isdigit():
            return None
        if len(parts) == 3:
            return cls(parts[0], parts[2])
        nodes = tuple(parts[4].split(","))
        if parts[3] != "within" or not all(_NODE.fullmatch(node) for node in nodes):
            return None
        return cls(parts[0], parts[2], nodes)


def own_account(user: Mapping[str, Any]) -> str | None:
    """The account id readers have; apps are another account type."""
    account = user.get("accountId")
    if user.get("accountType") != "atlassian":
        return None
    return account if isinstance(account, str) and account else None
