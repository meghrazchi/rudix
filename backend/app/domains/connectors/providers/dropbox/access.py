"""Pure functions: Dropbox sharing answers to ``ItemAccess``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode

# "traverse" only passes through and "no_access" is not a member.
_READ_LEVELS = frozenset({"owner", "editor", "viewer", "viewer_no_comment"})


def _can_read(member: Mapping[str, Any]) -> bool:
    level = member.get("access_type")
    return isinstance(level, dict) and level.get(".tag") in _READ_LEVELS


def member_ids(pages: Iterable[Mapping[str, Any]]) -> tuple[list[str], list[str]]:
    """``(account ids, group ids)`` that can read. Pending invitees are not readers."""
    users: set[str] = set()
    groups: set[str] = set()
    for page in pages:
        for member in page.get("users") or []:
            account = (member.get("user") or {}).get("account_id")
            if account and _can_read(member):
                users.add(str(account))
        for member in page.get("groups") or []:
            group = (member.get("group") or {}).get("group_id")
            if group and _can_read(member):
                groups.add(str(group))
    return sorted(users), sorted(groups)


def verified_emails(accounts: Iterable[Mapping[str, Any]]) -> dict[str, str | None]:
    """Account id to verified address (None if unverified). Disabled accounts are left out."""
    found: dict[str, str | None] = {}
    for account in accounts:
        if account.get("account_id") and not account.get("disabled"):
            email = account.get("email") if account.get("email_verified") is True else None
            found[str(account["account_id"])] = email
    return found


def member_principals(profiles: Iterable[Mapping[str, Any]]) -> tuple[AccessPrincipal, ...]:
    """Active members of a team group, under the same ids as sharing answers use."""
    people: list[AccessPrincipal] = []
    for profile in profiles:
        identifier = profile.get("account_id") or profile.get("team_member_id")
        if identifier and (profile.get("status") or {}).get(".tag") == "active":
            email = profile.get("email") if profile.get("email_verified") is True else None
            people.append(AccessPrincipal.user(str(identifier), email))
    return tuple(people)


def shared_access(
    users: Iterable[str], groups: Iterable[str], emails: Mapping[str, str | None]
) -> ItemAccess:
    """An id without an address in ``emails`` matches nobody by address."""
    readers = [AccessPrincipal.user(user, emails.get(user)) for user in users]
    readers += [AccessPrincipal.group(group) for group in groups]
    return ItemAccess.restricted(readers)


def combine(first: ItemAccess, second: ItemAccess) -> ItemAccess:
    """Readers of either; unknown when one side could not be read."""
    if ItemAccessMode.unknown in (first.mode, second.mode):
        return ItemAccess.unknown()
    return ItemAccess.restricted([*first.readers, *second.readers])
