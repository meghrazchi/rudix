"""Who can read a space. Pure functions over GitBook's answers.

A space is read by the people GitBook lists with a role on it, as far as they are active members
(or guests) of the organization. It is open to everyone only through a published site that is
``public``; unlisted, share-link and visitor-authenticated sites are not.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.providers.gitbook.registration import ID_PATTERN
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

ROLES = frozenset({"admin", "create", "edit", "review", "comment", "read"})

Members = Mapping[str, str | None]


def valid_id(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(ID_PATTERN, value) else None


def _email(user: Mapping[str, Any]) -> str | None:
    value = user.get("email")
    return value if isinstance(value, str) and 3 <= len(value) <= 320 and "@" in value else None


def active_members(rows: Iterable[Mapping[str, Any]]) -> dict[str, str | None]:
    """User id to address. Disabled, and unclear, memberships give nothing."""
    found: dict[str, str | None] = {}
    for row in rows:
        user = row.get("user")
        if row.get("disabled") is not False or not isinstance(user, Mapping):
            continue
        if user_id := valid_id(user.get("id")):
            found[user_id] = _email(user)
    return found


def space_readers(rows: Iterable[Mapping[str, Any]], members: Members) -> ItemAccess:
    readers: list[AccessPrincipal] = []
    for row in rows:
        user = row.get("user")
        if row.get("permission") not in ROLES or not isinstance(user, Mapping):
            continue
        user_id = valid_id(user.get("id"))
        if user_id is not None and user_id in members:
            readers.append(AccessPrincipal.user(user_id, members[user_id]))
    return ItemAccess.restricted(readers)


def is_public_site(site: Mapping[str, Any]) -> bool:
    """Published for everyone, and the same for everyone."""
    if site.get("published") is not True or site.get("visibility") != "public":
        return False
    adaptive = site.get("adaptiveContent")
    if isinstance(adaptive, Mapping):
        return adaptive.get("enabled") is False
    # GitBook leaves the settings of a site out for people who do not manage it. A missing one
    # means "off" only to an account that would see it.
    may = site.get("permissions")
    return (
        adaptive is None
        and isinstance(may, Mapping)
        and (may.get("admin") is True or may.get("viewAdaptiveSchema") is True)
    )


def _no_condition(row: Mapping[str, Any]) -> bool:
    # GitBook leaves the field out when there is none; anything else there closes.
    return row.get("condition") in (None, "")


def _open_space(site_space: object) -> str | None:
    if not isinstance(site_space, Mapping):
        return None
    space = site_space.get("space")
    if (
        site_space.get("draft") is not False
        or site_space.get("hidden")
        or not _no_condition(site_space)
        or not isinstance(space, Mapping)
    ):
        return None
    return valid_id(space.get("id"))


def open_spaces(structure: Mapping[str, Any]) -> set[str]:
    """The spaces a public site shows to everyone, from its navigation structure.

    Every section group and section on the way has to be read, be live, and have no
    condition. A space that says it is in a section, outside of one, is not counted, and
    neither is a section or group whose group above is not in the answer.
    """
    nodes = structure.get("structure")
    kind = structure.get("type")
    if not isinstance(nodes, list):
        return set()
    if kind == "siteSpaces":
        found = (_open_space(n) for n in nodes if isinstance(n, Mapping) and not n.get("section"))
        return {space for space in found if space}
    opened: set[str] = set()
    stack: list[Any] = []
    if kind == "sections":
        stack += [n for n in nodes if isinstance(n, Mapping) and not n.get("sectionGroup")]
    while stack:
        node = stack.pop()
        if (
            not isinstance(node, Mapping)
            or node.get("draft") is not False
            or not _no_condition(node)
        ):
            continue
        below = node.get("children")
        entries = node.get("siteSpaces")
        if node.get("object") == "site-section-group" and isinstance(below, list):
            stack += below
        elif (
            node.get("object") == "site-section"
            and not node.get("hidden")
            and isinstance(entries, list)
        ):
            opened |= {space for entry in entries if (space := _open_space(entry))}
    return opened
