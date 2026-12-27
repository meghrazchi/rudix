"""Help Scout permissions to ``ItemAccess``. Pure functions.

Readers are users of the account who have signed in at least once. Teams, pending
invitations, and entries with an unknown role are left out.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Literal

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

USERS_GROUP = "users"
INBOX_GROUP_PREFIX = "inbox:"
_ROLES = frozenset({"owner", "admin", "user", "light user"})

# ``public``: on the open web. ``users``: every user of the account. ``unknown``: closed.
Mode = Literal["public", "users", "unknown"]


def article_access(mode: Mode) -> ItemAccess:
    if mode == "public":
        return ItemAccess.public()
    if mode == "users":
        return ItemAccess.restricted([AccessPrincipal.group(USERS_GROUP)])
    return ItemAccess.unknown()


def inbox_access(inbox_id: int) -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(f"{INBOX_GROUP_PREFIX}{inbox_id}")])


def is_open_site(site: Mapping[str, Any], restriction: Mapping[str, Any]) -> bool:
    """A Docs site that anyone can read without signing in. A missing field means no."""
    return (
        site.get("status") == "active"
        and site.get("hasPublicSite") is True
        and restriction.get("enabled") is False
    )


def people(rows: Iterable[Mapping[str, Any]]) -> tuple[AccessPrincipal, ...]:
    found = []
    for row in rows:
        number = row.get("id")
        role = row.get("role")
        # In doubt a person is left out: who never signed in has not accepted the invitation.
        if type(number) is not int or row.get("type") != "user" or not row.get("lastVisit"):
            continue
        if not isinstance(role, str) or role.lower() not in _ROLES:
            continue
        email = row.get("email")
        usable = email if isinstance(email, str) and len(email) <= 320 else None
        found.append(AccessPrincipal.user(str(number), usable))
    return tuple(found)
