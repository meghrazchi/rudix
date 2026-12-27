"""Who can see a Wrike folder, project, or task. Pure functions.

``sharedIds`` of an item names people and user groups it is shared with directly: they can read
it, whatever else applies. Sharing also flows down from folders, projects, parent tasks, and the
space, unless "Selective Sharing" (Enterprise plans) stops it. That switch is in no answer of
the API, so inheritance is applied only when the account cannot have it, or the admin says it is
not used. Without it, readers are only those of the item itself, which closes and never opens.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.wrike.config import is_id
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

# Plans without Selective Sharing and Locked spaces.
PLANS_WITH_PLAIN_INHERITANCE = frozenset({"Free", "Premium", "Business", "CreativeBusiness"})
EVERYONE = "everyone:account"
_SPACE = "space:"
_GROUP = "group:"
_MAX_ANCESTORS = 2000


def ids(value: object) -> tuple[str, ...]:
    """The valid ids of a list; nothing when the field is missing."""
    if not isinstance(value, list):
        return ()
    return tuple(sorted({entry for entry in value if is_id(entry)}))


@dataclass(frozen=True)
class Person:
    email: str | None
    # A regular user of the account: not external and not a collaborator.
    regular: bool


@dataclass(frozen=True)
class Directory:
    """The contacts of the account: active people and user groups."""

    people: Mapping[str, Person]
    groups: frozenset[str]
    names: Mapping[str, str]

    def principal(self, contact_id: str) -> AccessPrincipal | None:
        """Deactivated, pending, and unknown contacts give nothing."""
        if contact_id in self.groups:
            return AccessPrincipal.group(f"{_GROUP}{contact_id}")
        person = self.people.get(contact_id)
        if person is None:
            return None
        return AccessPrincipal.user(contact_id, person.email)


def read_directory(contacts: Iterable[Mapping[str, Any]], account_id: str) -> Directory:
    people: dict[str, Person] = {}
    groups: set[str] = set()
    names: dict[str, str] = {}
    for contact in contacts:
        contact_id = contact.get("id")
        if not isinstance(contact_id, str) or not is_id(contact_id):
            continue
        parts = (contact.get("firstName"), contact.get("lastName"))
        names[contact_id] = " ".join(" ".join(str(part or "") for part in parts).split())
        if contact.get("deleted") is not False:
            continue
        if contact.get("type") == "Group":
            groups.add(contact_id)
        elif contact.get("type") == "Person":
            for profile in contact.get("profiles") or []:
                if (
                    isinstance(profile, dict)
                    and profile.get("accountId") == account_id
                    and profile.get("active") is True
                ):
                    email = profile.get("email")
                    regular = profile.get("role") == "User" and profile.get("external") is False
                    people[contact_id] = Person(
                        str(email) if isinstance(email, str) and len(email) <= 320 else None,
                        regular,
                    )
    return Directory(people, frozenset(groups), names)


def space_group(space_id: str) -> str:
    return f"{_SPACE}{space_id}"


def space_of_group(group: str) -> str | None:
    value = group.removeprefix(_SPACE)
    return value if group.startswith(_SPACE) and is_id(value) else None


def user_group_of(group: str) -> str | None:
    value = group.removeprefix(_GROUP)
    return value if group.startswith(_GROUP) and is_id(value) else None


@dataclass(frozen=True)
class Folder:
    """A space, folder, or project."""

    id: str
    parents: tuple[str, ...]
    # None: Wrike did not say.
    shared: tuple[str, ...] | None
    live: bool
    title: str = ""
    description: str = ""
    permalink: str = ""
    updated: str = ""
    project: Mapping[str, Any] | None = None


@dataclass
class Tree:
    """The folders that were read, and how sharing flows through them."""

    directory: Directory
    inherit: bool
    open_public_spaces: bool
    folders: dict[str, Folder] = field(default_factory=dict)
    # Space id -> access type ("Public", "Private", "Locked", "Personal").
    spaces: Mapping[str, str] = field(default_factory=dict)

    def _direct(self, shared: Iterable[str]) -> list[AccessPrincipal]:
        found = (self.directory.principal(entry) for entry in shared)
        return [principal for principal in found if principal is not None]

    def folder_readers(self, start: Iterable[str]) -> list[AccessPrincipal]:
        """Readers through these folders, and through their parents while sharing flows."""
        readers: list[AccessPrincipal] = []
        queue = list(start)
        seen: set[str] = set()
        while queue and len(seen) < _MAX_ANCESTORS:
            folder_id = queue.pop()
            folder = self.folders.get(folder_id)
            if folder_id in seen or folder is None or not folder.live:
                continue
            seen.add(folder_id)
            readers += self._direct(folder.shared or ())
            if folder_id in self.spaces:
                readers.append(AccessPrincipal.group(space_group(folder_id)))
                if self.inherit and self.open_public_spaces and self.spaces[folder_id] == "Public":
                    readers.append(AccessPrincipal.group(EVERYONE))
            if self.inherit:
                queue += folder.parents
        return readers

    def folder_access(self, folder_id: str) -> ItemAccess:
        return _closed_when_empty(self.folder_readers([folder_id]))

    def task_access(
        self, task: Mapping[str, Any], parent_tasks: Iterable[Mapping[str, Any]]
    ) -> ItemAccess:
        readers = self._direct(ids(task.get("sharedIds")))
        if self.inherit:
            folders = [*ids(task.get("parentIds")), *ids(task.get("superParentIds"))]
            for parent in parent_tasks:
                readers += self._direct(ids(parent.get("sharedIds")))
                folders += ids(parent.get("parentIds"))
            readers += self.folder_readers(folders)
        return _closed_when_empty(readers)


def _closed_when_empty(readers: list[AccessPrincipal]) -> ItemAccess:
    return ItemAccess.restricted(readers) if readers else ItemAccess.unknown()
