"""Who can read the content of a team, and who belongs to it.

Everything a team holds is readable by its members: API v3 has no view limit on a published
question, article or collection (the permissions of an article say who may edit it). Rudix
therefore gives every item to one group, the people the team lists. Never ``public()``: the
team is not the customer's whole account.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.providers.stack_overflow.config import Account
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.sdk.content_hash import hash_text


def members_group_id(account: Account) -> str:
    """Names the team, so that items of another team never get the members of this one."""
    return f"members:{hash_text(account.scope.lower())[:32]}"


def team_access(account: Account) -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(members_group_id(account))])


def _email(row: Mapping[str, Any]) -> str | None:
    value = row.get("email")
    return value.strip() if isinstance(value, str) and "@" in value and len(value) <= 320 else None


def members(rows: Iterable[Mapping[str, Any]]) -> tuple[AccessPrincipal, ...]:
    people = {row["id"]: AccessPrincipal.user(str(row["id"]), _email(row)) for row in rows}
    return tuple(people[number] for number in sorted(people))


def shows_addresses(rows: Iterable[Mapping[str, Any]], own_id: int) -> bool:
    """Only administrators see the addresses of others; alone, there is nothing to see."""
    # Built-in accounts such as "Community" have ids below one and no address.
    others = [row for row in rows if row["id"] > 0 and row["id"] != own_id]
    return not others or any(_email(row) for row in others)
