"""Zendesk permissions to ``ItemAccess``, and who belongs to a group. Pure functions.

Readers are Zendesk staff only. End users of the help desk are external people: they are
never listed, so they can never be matched to a Rudix user. In doubt a person is left out.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from enum import IntEnum
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

SEGMENT_PREFIX = "segment:"
TICKET_GROUP_PREFIX = "ticket-group:"
NO_GROUP = "none"

_STRONG_VERIFICATION = frozenset({"full", "sso", "embed"})


class Reach(IntEnum):
    """Which ticket groups an agent reads, narrowest first."""

    none = 0
    groups = 1  # their own groups
    groups_public = 2  # their own groups, every public group, tickets without a group
    all = 3  # as above; private groups still need membership


def is_staff(user: Mapping[str, Any]) -> bool:
    return (
        user.get("role") in ("agent", "admin")
        and user.get("active") is True
        and user.get("suspended") is False
    )


def verified_email(user_id: object, identities: Collection[Mapping[str, Any]]) -> str | None:
    """The primary address, only when Zendesk verified that very identity."""
    for identity in identities:
        if (
            identity.get("user_id") != user_id
            or identity.get("type") != "email"
            or identity.get("primary") is not True
        ):
            continue
        method = identity.get("verification_method")
        verified = (
            identity.get("verified") is True if method is None else method in _STRONG_VERIFICATION
        )
        value = identity.get("value")
        # A longer value is no address and would fail the principal, naming it in the error.
        return value if verified and isinstance(value, str) and len(value) <= 320 else None
    return None


def person(user: Mapping[str, Any], identities: Collection[Mapping[str, Any]]) -> AccessPrincipal:
    return AccessPrincipal.user(str(user["id"]), verified_email(user.get("id"), identities))


def article_access(article: Mapping[str, Any]) -> ItemAccess:
    """``user_segment_id: null`` means everyone; a missing key means we do not know.

    Permission groups decide who edits an article and are not used: that only narrows.
    """
    several = article.get("user_segment_ids") or []
    ids = {value for value in several if isinstance(value, int)}
    single = article.get("user_segment_id")
    if isinstance(single, int):
        ids.add(single)
    if ids:
        return ItemAccess.restricted(
            AccessPrincipal.group(f"{SEGMENT_PREFIX}{value}") for value in ids
        )
    if "user_segment_id" in article and single is None and not several:
        return ItemAccess.public()
    return ItemAccess.unknown()


def ticket_access(ticket: Mapping[str, Any], assignee: AccessPrincipal | None) -> ItemAccess:
    """The ticket's group decides; the assigned agent can always open it."""
    if "group_id" not in ticket:
        return ItemAccess.unknown()
    group_id = ticket["group_id"]
    name = NO_GROUP if group_id is None else str(group_id)
    readers = [AccessPrincipal.group(f"{TICKET_GROUP_PREFIX}{name}")]
    if assignee is not None:
        readers.append(assignee)
    return ItemAccess.restricted(readers)


def agent_reach(user: Mapping[str, Any], custom_roles: Mapping[object, Mapping[str, Any]]) -> Reach:
    """The stricter of the user's ticket restriction and their custom role."""
    if "ticket_restriction" not in user:
        return Reach.none
    reach = {None: Reach.all, "groups": Reach.groups}.get(user["ticket_restriction"], Reach.none)
    role_id = user.get("custom_role_id")
    if role_id is None:
        return reach
    config = custom_roles.get(role_id, {}).get("configuration")
    if not isinstance(config, dict) or config.get("brands_ticket_access") not in (None, "all"):
        return Reach.none
    by_tickets = {
        "all": Reach.all,
        "within-groups": Reach.groups,
        "within-groups-and-public-groups": Reach.groups_public,
    }.get(str(config.get("ticket_access")), Reach.none)
    by_groups = {None: Reach.all, "all": Reach.all, "within-groups": Reach.groups}.get(
        config.get("groups_ticket_access"), Reach.none
    )
    return min(reach, by_tickets, by_groups)


def reads_group(user: Mapping[str, Any], reach: Reach, *, member: bool, public_group: bool) -> bool:
    """Whether a staff member reads the tickets of a group. Admins read everything."""
    if user.get("role") == "admin":
        return True
    if member:
        return reach > Reach.none
    return public_group and reach >= Reach.groups_public


def in_segment(
    user: Mapping[str, Any], segment: Mapping[str, Any], group_members: Collection[object]
) -> bool:
    """Whether a staff member matches a Help Center user segment.

    All filled criteria must hold. Agents outside them are left out even when Zendesk lets
    them in as knowledge admins.
    """
    if segment.get("user_type") not in ("staff", "signed_in_users"):
        return False
    added = segment.get("added_user_ids") or []
    if user.get("id") in added:
        return True
    tags = set(user.get("tags") or [])
    all_tags = segment.get("tags") or []
    any_tags = segment.get("or_tags") or []
    groups = segment.get("group_ids") or []
    organizations = segment.get("organization_ids") or []
    if not (all_tags or any_tags or groups or organizations):
        return not added
    return (
        tags.issuperset(all_tags)
        and (not any_tags or not tags.isdisjoint(any_tags))
        and (not groups or user.get("id") in group_members)
        and (not organizations or user.get("organization_id") in organizations)
    )
