"""Board visibility of monday.com to ``ItemAccess``. Pure functions.

Everything on a board has the board's readers. The API does not report two restrictions of the
higher plans: columns, and items, that only some board members may see. The connected account may
be one of those who see them, whatever its role. Board owners always see everything, so on such
a plan only they become readers, until the administrator says that nothing is hidden.

A main board is open to the whole account but not to guests, so it is no public document: its
readers are the group ``EVERYONE``, which leaves the guests out.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

TEAM_PREFIX = "team:"
WORKSPACE_PREFIX = "workspace:"
EVERYONE = "everyone"
# The id monday.com gives the team of all account members.
_EVERYONE_TEAM = "-1"
_PLANS_WITHOUT_HIDING = frozenset({"free", "basic", "standard"})
_OPEN = "public"
_BY_INVITATION = frozenset({"private", "share"})


def person(user: Any) -> AccessPrincipal | None:
    """An active account; its address only when monday.com has confirmed it."""
    if not isinstance(user, dict) or user.get("status") != "ACTIVE" or not user.get("id"):
        return None
    email = user.get("email")
    confirmed = user.get("is_email_confirmed") is True and isinstance(email, str)
    return AccessPrincipal.user(
        str(user["id"]), email if confirmed and len(str(email)) <= 320 else None
    )


def people(users: Any) -> list[AccessPrincipal]:
    listed = users if isinstance(users, list) else []
    return [reader for user in listed if (reader := person(user)) is not None]


def teams(rows: Any) -> list[AccessPrincipal]:
    ids = [str(row["id"]) for row in rows or [] if isinstance(row, dict) and row.get("id")]
    return [
        AccessPrincipal.group(EVERYONE if team == _EVERYONE_TEAM else f"{TEAM_PREFIX}{team}")
        for team in ids
    ]


def plan_can_hide(me: Any) -> bool:
    """Whether the account's plan offers hidden columns or items; yes when it is not clear."""
    account = me.get("account") if isinstance(me, dict) else None
    if not isinstance(account, dict) or account.get("is_during_trial") is not False:
        return True
    return str(account.get("tier") or "").lower() not in _PLANS_WITHOUT_HIDING


def board_access(board: Mapping[str, Any], me: Any, *, nothing_hidden: bool) -> ItemAccess:
    """The readers of a board or doc; unknown when monday.com left out a part of the answer."""
    owners, subscribers = board.get("owners"), board.get("subscribers")
    if not isinstance(owners, list) or not isinstance(subscribers, list):
        return ItemAccess.unknown()
    closest = [*people(owners), *teams(board.get("team_owners"))]
    members = [*closest, *people(subscribers), *teams(board.get("team_subscribers"))]
    kind = board.get("board_kind")
    if kind in _BY_INVITATION:
        access = ItemAccess.restricted(members)
    elif kind == _OPEN:
        access = _open_board(board, members)
    else:
        return ItemAccess.unknown()
    if not nothing_hidden and board.get("type") != "document" and plan_can_hide(me):
        return ItemAccess.restricted(closest)
    return access


def _open_board(board: Mapping[str, Any], members: list[AccessPrincipal]) -> ItemAccess:
    """A main board: for the whole account, or for the members of a closed workspace."""
    if "workspace_id" not in board:
        return ItemAccess.unknown()
    number = board["workspace_id"]
    everyone = ItemAccess.restricted([*members, AccessPrincipal.group(EVERYONE)])
    if number is None or str(number) == "-1":
        return everyone  # the main workspace, which every member can open
    workspace = board.get("workspace")
    kind = workspace.get("kind") if isinstance(workspace, dict) else None
    if kind == "open":
        return everyone
    if kind == "closed":
        return ItemAccess.restricted(
            [*members, AccessPrincipal.group(f"{WORKSPACE_PREFIX}{number}")]
        )
    return ItemAccess.unknown()


def account_of(me: Any) -> str:
    """The monday.com account a token is for; empty when the answer does not say."""
    account = me.get("account") if isinstance(me, dict) else None
    return str(account.get("id") or "") if isinstance(account, dict) else ""


def own_account(me: Any, *, account: object) -> str | None:
    """The person of a token, only in the connected monday.com account."""
    principal = person(me)
    if principal is None or not account or account_of(me) != account:
        return None
    return principal.provider_id
