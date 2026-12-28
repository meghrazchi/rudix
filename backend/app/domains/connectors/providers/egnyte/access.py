"""Pure functions: the permissions of an Egnyte folder to ``ItemAccess``.

Egnyte sets permissions on folders and reports what holds on a folder, inherited entries
included. A person's own entry wins over the entries of groups. Rudix cannot say "this group
without Ann", so that becomes a group of its own, ``<group>|without:<id>``, whose members
``fetch_group_members`` resolves.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

# "Nav" only passes through, "None" is no access. "Viewer Only" reads in the browser.
_READS = frozenset({"viewer only", "viewer", "editor", "full", "owner"})
# Groups Egnyte builds itself. They are not in the list of groups; the user type decides.
DEFAULT_GROUPS: dict[str, tuple[str, frozenset[str]]] = {
    "all administrators": ("default:admins", frozenset({"admin"})),
    "all power users": ("default:power", frozenset({"power"})),
    "all standard users": ("default:standard", frozenset({"standard"})),
    "all standard users and power users": (
        "default:standard-power",
        frozenset({"standard", "power"}),
    ),
}
_DEFAULT_TYPES = dict(DEFAULT_GROUPS.values())
_CUSTOM = "group:"
_WITHOUT = "|without:"
_MAX_ID = 255


@dataclass(frozen=True)
class Person:
    id: str
    email: str | None
    kind: str
    # Off for disabled users and service accounts: they read nothing in Rudix.
    active: bool


@dataclass
class Directory:
    """Everybody of one Egnyte domain, and the custom groups by name."""

    people: dict[str, Person]
    # None for a name two groups share.
    groups: dict[str, str | None]
    read_at: float
    # Requests spent on it, which decides how long it is kept.
    calls: int
    # Custom group id -> ids of its members, read when needed. None: the group is deleted.
    members: dict[str, frozenset[str] | None] = field(default_factory=dict)

    def group_id(self, name: str) -> str | None:
        name = name.casefold()
        if name in DEFAULT_GROUPS:
            return DEFAULT_GROUPS[name][0]
        found = self.groups.get(name)
        return f"{_CUSTOM}{found}" if found else None


def parse_person(entry: Mapping[str, Any]) -> tuple[str, Person] | None:
    name, number = entry.get("userName"), entry.get("id")
    if not isinstance(name, str) or not name or type(number) is not int:
        return None
    email = entry.get("email")
    usable = isinstance(email, str) and "@" in email and len(email) <= 320
    # A new address that is not confirmed yet names nobody.
    confirmed = usable and entry.get("emailChangePending") is not True
    active = entry.get("active") is True and entry.get("isServiceAccount") is not True
    person = Person(
        id=str(number),
        email=str(email) if confirmed else None,
        kind=str(entry.get("userType") or "").lower(),
        active=active,
    )
    return name.casefold(), person


def _entries(permissions: Mapping[str, Any], name: str) -> list[tuple[str, bool]] | None:
    """(subject, can read) of the people or groups; None when the answer is not usable."""
    rows = permissions.get(name)
    if rows is None:
        return []
    if not isinstance(rows, list):
        return None
    found: list[tuple[str, bool]] = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("subject"), str):
            return None
        found.append((row["subject"], str(row.get("permission")).lower() in _READS))
    return found


def folder_access(permissions: object, directory: Directory) -> tuple[ItemAccess, bool]:
    """Who can read the files of a folder, and whether the directory lacks somebody named."""
    if not isinstance(permissions, dict):
        return ItemAccess.unknown(), False
    users, groups = _entries(permissions, "users"), _entries(permissions, "groups")
    # Egnyte names at least the administrators, so an empty list is no answer.
    if users is None or groups is None or not users + groups:
        return ItemAccess.unknown(), False
    readers: list[AccessPrincipal] = []
    without: set[str] = set()
    lacking = unclear = False
    for name, reads in users:
        person = directory.people.get(name.casefold())
        if person is None:
            lacking = True
            unclear = unclear or not reads
        elif not reads:
            without.add(person.id)
        elif person.active:
            readers.append(AccessPrincipal.user(person.id, person.email))
    granting = [name for name, reads in groups if reads]
    if granting and unclear:
        # Somebody is shut out and we cannot tell who: no group may open the folder.
        return ItemAccess.unknown(), True
    for name in granting:
        group_id = directory.group_id(name)
        if group_id is None:
            lacking = True
            continue
        if without:
            group_id = f"{group_id}{_WITHOUT}{','.join(sorted(without))}"
        if len(group_id) > _MAX_ID:
            return ItemAccess.unknown(), lacking
        readers.append(AccessPrincipal.group(group_id))
    return ItemAccess.restricted(readers), lacking


def split_group(group_id: str) -> tuple[str, frozenset[str]]:
    """The group itself and the people it is used without."""
    base, _, without = group_id.partition(_WITHOUT)
    return base, frozenset(without.split(",")) - {""}


def custom_id(base: str) -> str | None:
    return base.removeprefix(_CUSTOM) if base.startswith(_CUSTOM) else None


def default_members(base: str, directory: Directory) -> frozenset[str] | None:
    """People of a group Egnyte builds itself; None for a group that is none of them."""
    kinds = _DEFAULT_TYPES.get(base)
    if kinds is None:
        return None
    return frozenset(person.id for person in directory.people.values() if person.kind in kinds)


def principals(ids: Iterable[str], directory: Directory) -> tuple[AccessPrincipal, ...]:
    wanted = set(ids)
    return tuple(
        AccessPrincipal.user(person.id, person.email)
        for person in directory.people.values()
        if person.active and person.id in wanted
    )
