"""Who can open a base, from Airtable's answers. Pure functions.

Inside a base Airtable has no narrower reading rights: hidden fields, filtered views, and editing
permissions do not stop a collaborator from reading everything. So all records of a base have the
same readers, the collaborators of the base and of its workspace, and are sent as one group per
base. A changed collaborator then touches no record.

People who only use an interface, or only have a permission set, see a part of a base that the
API does not describe. They are no readers here.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.airtable.config import BASE_PATTERN, GROUP_PATTERN
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

READING_LEVELS = frozenset({"read", "comment", "edit", "create", "owner"})
_GROUP = "base:"
_PLACES = ("baseCollaborators", "workspaceCollaborators")


def group_id(base_id: str) -> str:
    return f"{_GROUP}{base_id}"


def base_of_group(group: str) -> str | None:
    base_id = group.removeprefix(_GROUP)
    known = group.startswith(_GROUP) and re.fullmatch(BASE_PATTERN, base_id)
    return base_id if known else None


def can_read(entry: Mapping[str, Any]) -> bool:
    return entry.get("permissionLevel") in READING_LEVELS


def _listed(base: Mapping[str, Any], kind: str) -> list[dict[str, Any]] | None:
    """The collaborators who read the whole base; None when Airtable left out a list."""
    lists = base.get(kind)
    found: list[dict[str, Any]] = []
    for place in _PLACES:
        entries = lists.get(place) if isinstance(lists, dict) else None
        if not isinstance(entries, list):
            return None
        found += [entry for entry in entries if isinstance(entry, dict) and can_read(entry)]
    return found


def base_access(base: Mapping[str, Any]) -> ItemAccess:
    """Unknown when Airtable did not say who works in the base."""
    if collaborators(base) is None:
        return ItemAccess.unknown()
    return ItemAccess.restricted([AccessPrincipal.group(group_id(str(base["id"])))])


def collaborators(base: Mapping[str, Any]) -> tuple[list[AccessPrincipal], list[str]] | None:
    """The people of a base, and the user groups that work in it."""
    individuals, groups = (
        _listed(base, "individualCollaborators"),
        _listed(base, "groupCollaborators"),
    )
    if individuals is None or groups is None:
        return None
    ids = {str(entry.get("groupId")) for entry in groups}
    return people(individuals), sorted(i for i in ids if re.fullmatch(GROUP_PATTERN, i))


def people(entries: list[Any]) -> list[AccessPrincipal]:
    """People with the address they sign in to Airtable with. An invitation that nobody accepted
    is in none of these lists."""
    found = []
    for entry in entries:
        if isinstance(entry, dict) and entry.get("userId"):
            email = str(entry.get("email") or "")
            found.append(
                AccessPrincipal.user(str(entry["userId"]), email if len(email) <= 320 else None)
            )
    return found
