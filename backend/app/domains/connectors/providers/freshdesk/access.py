"""Freshdesk permissions to ``ItemAccess``, and who belongs to a group. Pure functions.

Readers are full support agents. Customers (contacts) are external people and collaborators
are not full members: neither is ever listed. In doubt a person is left out.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

AGENTS_GROUP = "agents"
TICKET_GROUP_PREFIX = "tickets:"
NO_GROUP = "none"

# Folder visibility of the API. 1 is "All users".
ALL_USERS = 1
# Logged in users, agents, companies, bots, contact segments, company segments: who of the
# customers may read is not listed here, agents always may.
LIMITED = frozenset({2, 3, 4, 5, 6, 7})

GLOBAL_SCOPE = 1
GROUP_SCOPE = 2


def is_agent(user: Mapping[str, Any]) -> bool:
    return user.get("type") == "support_agent"


def person(user: Mapping[str, Any]) -> AccessPrincipal:
    """With the address only when the agent verified it (``contact.active``)."""
    contact = user.get("contact")
    email = None
    if isinstance(contact, Mapping) and contact.get("active") is True:
        value = contact.get("email")
        email = value if isinstance(value, str) and len(value) <= 320 else None
    return AccessPrincipal.user(str(user["id"]), email)


def article_access(visibility: object, *, open_above: bool) -> ItemAccess:
    """``open_above``: every folder above is for all users and the category is in a portal."""
    if type(visibility) is not int or visibility not in LIMITED | {ALL_USERS}:
        return ItemAccess.unknown()
    if visibility == ALL_USERS and open_above:
        return ItemAccess.public()
    return ItemAccess.restricted([AccessPrincipal.group(AGENTS_GROUP)])


def ticket_access(ticket: Mapping[str, Any], responder: AccessPrincipal | None) -> ItemAccess:
    """The ticket's group decides; the assigned agent can always open it."""
    if "group_id" not in ticket:
        return ItemAccess.unknown()
    group_id = ticket["group_id"]
    name = NO_GROUP if group_id is None else str(group_id)
    readers = [AccessPrincipal.group(f"{TICKET_GROUP_PREFIX}{name}")]
    if responder is not None:
        readers.append(responder)
    return ItemAccess.restricted(readers)


def reads_group(user: Mapping[str, Any], members: Collection[object]) -> bool:
    """Global access reads every ticket, group access the tickets of the own groups.
    Restricted access reads assigned tickets only, which the responder covers."""
    scope = user.get("ticket_scope")
    return scope == GLOBAL_SCOPE or (scope == GROUP_SCOPE and user.get("id") in members)
