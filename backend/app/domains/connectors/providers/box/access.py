"""Pure functions: Box collaborations and owners to ``ItemAccess``."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

# Roles that can at least see the content. "uploader" can only add files; unknown roles
# are left out.
_READER_ROLES = frozenset(
    {"owner", "co-owner", "editor", "viewer", "previewer", "viewer uploader", "previewer uploader"}
)
# Box's anonymous user.
_ANONYMOUS_ID = "2"


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def user_principal(user: object) -> AccessPrincipal | None:
    """A person from a Box user object; the login is the account's primary email."""
    if not isinstance(user, dict) or user.get("is_active") is False:
        return None
    user_id = str(user.get("id") or "").strip()
    if not user_id or user_id == _ANONYMOUS_ID:
        return None
    login = str(user.get("login") or "").strip()
    email = login if "@" in login and len(login) <= 320 else None
    return AccessPrincipal.user(user_id, email)


def collaboration_reader(entry: dict[str, Any], *, now: datetime) -> AccessPrincipal | None:
    """The principal of one collaboration, when it gives read access right now."""
    if entry.get("status") != "accepted" or entry.get("role") not in _READER_ROLES:
        return None
    if expires := entry.get("expires_at"):
        until = parse_time(expires)
        if until is None or until <= now:
            return None
    target = entry.get("accessible_by")
    if not isinstance(target, dict):
        return None
    if target.get("type") == "group":
        group_id = str(target.get("id") or "").strip()
        return AccessPrincipal.group(group_id) if group_id else None
    return user_principal(target) if target.get("type") == "user" else None


def item_access(levels: Iterable[list[AccessPrincipal] | None], *, owner: object) -> ItemAccess:
    """Access cascades: the union of every level. One unreadable level makes it unknown.

    Shared links (also "company" and "open" ones) are deliberately not considered.
    """
    readers: list[AccessPrincipal] = []
    for level in levels:
        if level is None:
            return ItemAccess.unknown()
        readers.extend(level)
    if principal := user_principal(owner):
        readers.append(principal)
    return ItemAccess.restricted(readers)


def own_account(user: dict[str, Any]) -> str | None:
    if user.get("type") != "user" or user.get("status") != "active":
        return None
    principal = user_principal(user)
    return principal.provider_id if principal is not None else None
