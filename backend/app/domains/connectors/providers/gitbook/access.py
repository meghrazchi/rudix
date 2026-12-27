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
    adaptive = site.get("adaptiveContent")
    return (
        site.get("published") is True
        and site.get("visibility") == "public"
        and (
            adaptive is None or (isinstance(adaptive, Mapping) and adaptive.get("enabled") is False)
        )
    )


def open_space(site_space: Mapping[str, Any]) -> str | None:
    """The space a public site shows to everyone through this entry."""
    space = site_space.get("space")
    if (
        site_space.get("draft") is not False
        or site_space.get("hidden")
        or site_space.get("condition")
        or not isinstance(space, Mapping)
    ):
        return None
    return valid_id(space.get("id"))
