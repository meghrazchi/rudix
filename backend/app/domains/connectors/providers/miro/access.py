"""Board sharing of Miro to ``ItemAccess``. Pure functions.

A board is open to its members, to the team, to the organization, or to anyone with its link;
the widest of these counts. Members, team, and organization are sent as groups. Link sharing
adds nobody: the link has to be known. No board is ever ``public``: guests of the account are
not part of any of these groups unless they are members of the board.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.miro.config import is_number
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

BOARD_PREFIX = "board:"
TEAM_PREFIX = "team:"
ORGANIZATION = "organization"
_OPEN = frozenset({"view", "comment", "edit"})


def own_account(context: Mapping[str, Any], team_id: str) -> str | None:
    """The person of a token, only when it is for the connected team."""
    team, user = context.get("team"), context.get("user")
    if not isinstance(team, dict) or not isinstance(user, dict) or str(team.get("id")) != team_id:
        return None
    user_id = str(user.get("id"))
    return user_id if is_number(user_id) else None


def board_access(board: Mapping[str, Any], team_id: str) -> ItemAccess:
    """Unknown when Miro does not say how the board is shared."""
    policy = board.get("policy")
    sharing = policy.get("sharingPolicy") if isinstance(policy, dict) else None
    if not isinstance(sharing, dict) or "teamAccess" not in sharing:
        return ItemAccess.unknown()
    readers = [AccessPrincipal.group(f"{BOARD_PREFIX}{board['id']}")]
    if sharing["teamAccess"] in _OPEN:
        readers.append(AccessPrincipal.group(f"{TEAM_PREFIX}{team_id}"))
    if sharing.get("organizationAccess") in _OPEN:
        readers.append(AccessPrincipal.group(ORGANIZATION))
    return ItemAccess.restricted(readers)
