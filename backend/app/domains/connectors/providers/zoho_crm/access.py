"""Who may read a record, from what an administrator can prove through the API. Pure functions.

Zoho decides in two steps. The profile of a person must allow viewing the module. Then the
module's organization-wide default applies: when it is public, every such person reads every
record; when it is private, the owner, the people in roles above the owner, and administrators
do. Sharing rules, records shared by hand, territories, the reporting hierarchy, and data
shared among peers only add readers. The API does not name those people, so they are left out:
they see less in Rudix than in Zoho, never more.

An item names one group, ``Deals:all`` or ``Deals:owner:<user id>``. Its people are worked out
after every sync, so a new role, profile, or default takes effect without reading any record.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.schemas.access import (
    AccessPrincipal,
    GroupMembers,
    ItemAccess,
)

PUBLIC_SHARING = frozenset({"public_read_only", "public_read_write", "public"})
_GROUP = re.compile(r"([A-Z][a-z]+):(?:all|owner:([0-9]{1,32}))")


@dataclass(frozen=True)
class User:
    """An active person who accepted the invitation."""

    email: str | None
    profile: str | None
    role: str | None
    admin: bool


@dataclass(frozen=True)
class People:
    users: Mapping[str, User]
    # Role -> the role it reports to.
    roles: Mapping[str, str | None]
    # Whether the organization uses the role hierarchy (and not the reporting hierarchy).
    by_role: bool
    # Module -> profiles that may view it.
    viewers: Mapping[str, frozenset[str]]
    # Module -> organization-wide default; a module that is missing is not known.
    sharing: Mapping[str, str]

    def may_view(self, module: str) -> dict[str, User]:
        profiles = self.viewers.get(module, frozenset())
        return {key: user for key, user in self.users.items() if user.profile in profiles}

    def is_public(self, module: str) -> bool:
        return self.sharing.get(module) in PUBLIC_SHARING

    def roles_above(self, role: str | None) -> set[str]:
        above: set[str] = set()
        at = self.roles.get(role) if role else None
        while at is not None and at not in above and at != role:
            above.add(at)
            at = self.roles.get(at)
        return above


def record_access(module: str, owner: Any, people: People) -> ItemAccess:
    if people.is_public(module):
        return ItemAccess.restricted([AccessPrincipal.group(f"{module}:all")])
    if people.sharing.get(module) != "private":
        return ItemAccess.unknown()
    key = owner.get("id") if isinstance(owner, Mapping) else None
    group = f"{module}:owner:{key}"
    if not isinstance(key, str) or _GROUP.fullmatch(group) is None:
        return ItemAccess.unknown()
    return ItemAccess.restricted([AccessPrincipal.group(group)])


def group_members(group_id: str, people: People) -> GroupMembers:
    """The people behind a group now; nobody when the module is not public any more, and
    nobody for a group of another kind."""
    match = _GROUP.fullmatch(group_id)
    found: dict[str, User] = {}
    if match is not None:
        module, owner = match[1], match[2]
        viewers = people.may_view(module)
        if owner is None:
            found = viewers if people.is_public(module) else {}
        else:
            boss = people.users.get(owner)
            above = people.roles_above(boss.role) if boss and people.by_role else set()
            found = {
                key: user
                for key, user in viewers.items()
                if key == owner or user.admin or user.role in above
            }
    return GroupMembers(
        group_id=group_id,
        members=tuple(AccessPrincipal.user(key, found[key].email) for key in sorted(found)),
    )
