"""Front permissions to ``ItemAccess``. Pure functions.

Readers are teammates of the company: visitors, bots, and blocked accounts are left out.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

TEAMMATES_GROUP = "teammates"
INBOX_GROUP_PREFIX = "inbox:"


def article_access(
    base_type: object, *, hidden: bool, internal_open: bool, external_open: bool
) -> ItemAccess:
    """``base_type`` of a published knowledge base. ``hidden``: the article is in a category
    that is only reached by its link. ``internal_open``: the admin said that no internal
    knowledge base is limited to teammate groups, ``external_open``: that no external one asks
    its visitors to log in. Front reports neither. Teammates see external ones inside Front."""
    teammates = ItemAccess.restricted([AccessPrincipal.group(TEAMMATES_GROUP)])
    if base_type == "external":
        return ItemAccess.public() if external_open and not hidden else teammates
    if base_type == "internal" and internal_open:
        return teammates
    return ItemAccess.unknown()


def conversation_access(inbox_ids: Iterable[str]) -> ItemAccess:
    return ItemAccess.restricted(
        AccessPrincipal.group(f"{INBOX_GROUP_PREFIX}{inbox_id}") for inbox_id in inbox_ids
    )


def people(rows: Iterable[Mapping[str, Any]]) -> tuple[AccessPrincipal, ...]:
    found = []
    for row in rows:
        # In doubt a person is left out.
        if row.get("type") != "user" or row.get("is_blocked") is not False:
            continue
        email = row.get("email")
        usable = email if isinstance(email, str) and len(email) <= 320 else None
        found.append(AccessPrincipal.user(str(row["id"]), usable))
    return tuple(found)
