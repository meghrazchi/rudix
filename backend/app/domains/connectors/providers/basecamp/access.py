"""Who may read an item. Pure functions.

Readers of an item are the people on its project, as two groups: everyone on the project, and
the team only. Clients read an item only when Basecamp says ``visible_to_clients`` is true for it
and for each of its comments; a missing value closes it to them. Only people of the type
``User`` count: agents, integrations, removed people, and unknown types get nothing. People
carry no email address, because Basecamp does not verify them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

_GROUP = re.compile(r"(all|team):([0-9]{1,15}):([0-9]{1,15})")


def item_access(
    account: str,
    project: str,
    row: Mapping[str, Any],
    comments: Sequence[Mapping[str, Any]],
) -> ItemAccess:
    """The team is always named, so that an item closed to clients between its listing and its
    download keeps the readers both answers allow."""
    shown = all(part.get("visible_to_clients") is True for part in (row, *comments))
    kinds = ("all", "team") if shown else ("team",)
    return ItemAccess.restricted(
        AccessPrincipal.group(f"{kind}:{account}:{project}") for kind in kinds
    )


def parse_group(group_id: str) -> tuple[str, str, str] | None:
    """(kind, account, project) of a group id made here."""
    found = _GROUP.fullmatch(group_id)
    return (found[1], found[2], found[3]) if found else None


def members(kind: str, people: Sequence[Mapping[str, Any]]) -> list[AccessPrincipal]:
    found = {
        str(person["id"])
        for person in people
        if type(person.get("id")) is int
        and person.get("personable_type") == "User"
        and (kind == "all" or person.get("client") is False)
    }
    return [AccessPrincipal.user(value) for value in sorted(found)]
