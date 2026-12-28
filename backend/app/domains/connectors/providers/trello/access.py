"""Who may open the cards of a board. Pure functions.

Never wider than Trello: a level that is not known, or a list that could not be read, closes the
board. Workspace admins who only see a private board through a paid plan are left out, because
Trello does not say which plan it is.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.domains.connectors.providers.trello.config import is_id
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

_GROUP = "workspace:"
_BOARD_ROLES = frozenset({"admin", "normal", "observer"})
# Guests of a Workspace are no members of it.
_WORKSPACE_ROLES = frozenset({"admin", "normal"})


def workspace_group(workspace_id: str) -> str:
    return f"{_GROUP}{workspace_id}"


def workspace_of(group_id: str) -> str | None:
    value = group_id.removeprefix(_GROUP)
    return value if group_id.startswith(_GROUP) and is_id(value) else None


def people(memberships: Sequence[Mapping[str, Any]], roles: frozenset[str]) -> list[str]:
    """The members who are in: invited but not confirmed, and deactivated ones, are not."""
    return sorted(
        {
            str(row["idMember"])
            for row in memberships
            if is_id(row.get("idMember"))
            and row.get("memberType") in roles
            and row.get("unconfirmed") is not True
            and row.get("deactivated") is not True
        }
    )


def workspace_people(memberships: Sequence[Mapping[str, Any]]) -> list[AccessPrincipal]:
    return [AccessPrincipal.user(member) for member in people(memberships, _WORKSPACE_ROLES)]


def board_access(
    board: Mapping[str, Any], memberships: Sequence[Mapping[str, Any]] | None
) -> ItemAccess:
    prefs = board.get("prefs")
    level = prefs.get("permissionLevel") if isinstance(prefs, Mapping) else None
    if level == "public":
        return ItemAccess.public()
    if level not in ("private", "org", "enterprise") or memberships is None:
        return ItemAccess.unknown()
    readers = [AccessPrincipal.user(member) for member in people(memberships, _BOARD_ROLES)]
    workspace = board.get("idOrganization")
    # An Enterprise board is also open to other Workspaces, which cannot be listed: narrower.
    if level != "private" and is_id(workspace):
        readers.append(AccessPrincipal.group(workspace_group(str(workspace))))
    return ItemAccess.restricted(readers)
