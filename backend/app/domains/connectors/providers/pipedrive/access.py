"""Who may read an item: Pipedrive's list of permitted users against the company's users.

Nothing is ever open to everybody: members of the Rudix organization without a Pipedrive seat
see nothing there either. What all users may read names one group of them.

Pipedrive's visibility levels (owner, visibility group, everyone) cannot be read as such: the
same number means different things per plan and the API does not name the members of a
visibility group. ``permittedUsers`` names the people, so it is the only thing trusted here.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.schemas.access import (
    AccessPrincipal,
    AccessPrincipalKind,
    GroupMembers,
    ItemAccess,
    ItemAccessMode,
)
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

# ``users:<highest id>``. Users who join later get a higher id. They come in with the full pass
# that follows, which asks again whether they may read each record.
_ALL_USERS = re.compile(r"users:([0-9]{1,18})")


@dataclass(frozen=True)
class User:
    name: str
    # Only of a person who accepted the invitation; None otherwise.
    email: str | None
    active: bool


@dataclass(frozen=True)
class Directory:
    """The users of the company, as the connected person sees them."""

    users: Mapping[int, User]
    # Without a company-wide administrator the list of users may be partial.
    complete: bool
    # Changes when people, roles, or rights change.
    fingerprint: str

    @property
    def active(self) -> frozenset[int]:
        return frozenset(key for key, user in self.users.items() if user.active)

    def name(self, user_id: Any) -> str | None:
        user = self.users.get(user_id) if isinstance(user_id, int) else None
        return user.name or None if user else None


def is_company_admin(me: Mapping[str, Any]) -> bool:
    return any(
        entry.get("app") == "global" and entry.get("admin") is True
        for entry in me.get("access") or []
        if isinstance(entry, dict)
    )


def read_directory(rows: Iterable[Any], me: Mapping[str, Any], settings: str) -> Directory:
    users: dict[int, User] = {}
    rights: list[list[Any]] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), int):
            raise ConnectorProviderUnavailableError("Pipedrive returned an invalid user list")
        active = row.get("active_flag") is True and row.get("is_deleted") is not True
        email = str(row.get("email") or "").strip()
        users[row["id"]] = User(
            name=" ".join(str(row.get("name") or "").split()),
            email=email if active and row.get("activated") is True and email else None,
            active=active,
        )
        access = sorted(
            json.dumps(entry, sort_keys=True) for entry in row.get("access") or [] if entry
        )
        rights.append(
            [row["id"], active, row.get("activated") is True, row.get("role_id"), access, email]
        )
    if me.get("id") not in users:
        raise ConnectorProviderUnavailableError("Pipedrive user list lacks the connected person")
    material = json.dumps([sorted(rights, key=lambda r: r[0]), is_company_admin(me), settings])
    return Directory(
        users=users,
        complete=is_company_admin(me),
        fingerprint=hashlib.sha256(material.encode("utf-8")).hexdigest()[:32],
    )


def item_access(permitted: frozenset[int], directory: Directory) -> ItemAccess:
    """The group of all users only when every active user of the company is permitted."""
    active = directory.active
    if directory.complete and active and active <= permitted:
        return ItemAccess.restricted([AccessPrincipal.group(f"users:{max(active)}")])
    return ItemAccess.restricted(
        AccessPrincipal.user(str(key), directory.users[key].email) for key in permitted & active
    )


def group_members(group_id: str, directory: Directory) -> GroupMembers:
    """The active users behind the group; nobody for a group of another kind."""
    match = _ALL_USERS.fullmatch(group_id)
    highest = int(match[1]) if match else -1
    return GroupMembers(
        group_id=group_id,
        members=tuple(
            AccessPrincipal.user(str(key), directory.users[key].email)
            for key in sorted(directory.active)
            if key <= highest
        ),
    )


def all_may_read(
    access: ItemAccess, permitted: frozenset[int] | None, directory: Directory
) -> bool:
    """Whether every reader of ``access`` may also see what ``permitted`` belongs to."""
    if permitted is None or access.mode is ItemAccessMode.unknown:
        return False
    if any(reader.kind is AccessPrincipalKind.group for reader in access.readers):
        return directory.active <= permitted
    return {int(reader.provider_id) for reader in access.readers} <= permitted
