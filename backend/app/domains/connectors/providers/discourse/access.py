"""Who can read a category, from its answer. Pure functions.

Each of the three category permissions (see, reply, create) allows reading. A category is
open to everyone only when a request without any key can read it; else its readers are the
listed groups, or all active members when ``everyone`` or ``logged_in_users`` is listed or
nothing restricts it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

# Automatic groups with fixed ids.
EVERYONE, ADMINS, MODERATORS, STAFF, ANONYMOUS, LOGGED_IN = 0, 1, 2, 3, 4, 5
TRUST_LEVEL_0, TRUST_LEVEL_4 = 10, 14
_PERMISSIONS = (1, 2, 3)


def members_group_id(site: str) -> str:
    return f"members:{site}"


def group_id(site: str, number: int) -> str:
    return f"group:{site}:{number}"


def category_access(site: str, category: Mapping[str, Any], *, anonymous: bool) -> ItemAccess:
    """``anonymous``: the category was read without a key."""
    restricted = category.get("read_restricted")
    if not isinstance(restricted, bool):
        return ItemAccess.unknown()
    members = AccessPrincipal.group(members_group_id(site))
    if not restricted:
        return ItemAccess.public() if anonymous else ItemAccess.restricted([members])
    rows = category.get("group_permissions")
    if not isinstance(rows, list):
        return ItemAccess.unknown()
    readers = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        number, permission = row.get("group_id"), row.get("permission_type")
        if type(number) is not int or permission not in _PERMISSIONS or number < 0:
            continue
        if number in (EVERYONE, LOGGED_IN):
            readers.append(members)
        elif number != ANONYMOUS:
            readers.append(AccessPrincipal.group(group_id(site, number)))
    return ItemAccess.restricted(readers)
