"""Reads what a run needs to know first: the chosen folders, spaces, people, and the plan."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.wrike.access import (
    PLANS_WITH_PLAIN_INHERITANCE,
    Folder,
    Tree,
    ids,
    read_directory,
)
from app.domains.connectors.providers.wrike.client import WrikeClient
from app.domains.connectors.providers.wrike.config import WrikeSettings, is_id
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

# More folders than this do not fit in one call of the engine.
MAX_FOLDERS = 5000
FOLDER_BATCH = 100
MAX_DEPTH = 20
# A refused or unreadable entry; the run goes on without it.
UNREADABLE = (ConnectorPermissionError, ConnectorContentError)


@dataclass
class Scope:
    tree: Tree
    account_id: str
    # The chosen locations that are not inside another chosen one.
    roots: tuple[str, ...]
    # The chosen folders and everything inside them.
    inside: frozenset[str]
    # False when a chosen location could not be read: nothing is then taken for moved away.
    complete: bool

    def projects(self) -> list[str]:
        folders = self.tree.folders
        return sorted(
            entry
            for entry in self.inside
            if entry in folders and folders[entry].live and folders[entry].project is not None
        )

    def digest(self) -> str:
        """Changes when readers of stored items can have changed without the items changing."""
        directory = self.tree.directory
        return hash_dict(
            [
                self.account_id,
                self.tree.inherit,
                sorted(self.inside),
                sorted(
                    [f.id, list(f.parents), list(f.shared or ()), f.live]
                    for f in self.tree.folders.values()
                ),
                sorted(self.tree.spaces.items()),
                sorted([key, p.email or "", p.regular] for key, p in directory.people.items()),
                sorted(directory.groups),
            ]
        )[:16]


def folder_of(entry: dict[str, Any]) -> Folder | None:
    folder_id = entry.get("id")
    if not isinstance(folder_id, str) or not is_id(folder_id):
        return None
    shared = entry.get("sharedIds")
    project = entry.get("project")
    return Folder(
        id=folder_id,
        parents=ids(entry.get("parentIds")),
        shared=ids(shared) if isinstance(shared, list) else None,
        live=entry.get("scope") == "WsFolder",
        title=str(entry.get("title") or ""),
        description=str(entry.get("description") or ""),
        permalink=str(entry.get("permalink") or ""),
        updated=str(entry.get("updatedDate") or entry.get("createdDate") or ""),
        project=project if isinstance(project, dict) else None,
    )


async def read_account(client: WrikeClient) -> tuple[str, str]:
    account = await client.one("/account")
    account_id = account.get("id")
    if not isinstance(account_id, str) or not is_id(account_id):
        raise ConnectorContentError("Wrike sent an account without its id")
    subscription = account.get("subscription")
    plan = subscription.get("type") if isinstance(subscription, dict) else None
    return account_id, str(plan or "")


async def read_folders(client: WrikeClient, wanted: Sequence[str]) -> list[Folder]:
    """Full entries, in batches. A batch that fails is asked again one by one."""
    found: list[Folder] = []
    for start in range(0, len(wanted), FOLDER_BATCH):
        batch = wanted[start : start + FOLDER_BATCH]
        params: dict[str, str | int] = {"descriptionFormat": "Markdown"}
        try:
            entries = await client.entries(f"/folders/{','.join(batch)}", params)
        except UNREADABLE:
            entries = []
            for folder_id in batch:
                try:
                    entries += await client.entries(f"/folders/{folder_id}", params)
                except UNREADABLE:
                    continue
        found += [folder for folder in map(folder_of, entries) if folder is not None]
    return found


async def _descendants(client: WrikeClient, root: str) -> set[str]:
    entries = await client.entries(f"/folders/{root}/folders")
    return {
        entry["id"]
        for entry in entries
        if entry.get("scope") == "WsFolder" and is_id(entry.get("id"))
    }


async def read_scope(client: WrikeClient, settings: WrikeSettings) -> Scope:
    account_id, plan = await read_account(client)
    contacts = await client.entries("/contacts")
    spaces = {
        entry["id"]: str(entry.get("accessType") or "")
        for entry in await client.entries("/spaces", {"withArchived": "true"})
        if is_id(entry.get("id"))
    }
    tree = Tree(
        directory=read_directory(contacts, account_id),
        inherit=settings.trust_inherited_sharing or plan in PLANS_WITH_PLAIN_INHERITANCE,
        open_public_spaces=settings.open_public_spaces,
        spaces=spaces,
    )
    below: dict[str, set[str]] = {}
    failure: Exception | None = None
    for root in settings.locations:
        try:
            below[root] = await _descendants(client, root)
        except UNREADABLE as exc:
            failure = exc
    if not below and failure is not None:
        raise failure
    roots = tuple(
        root
        for root in sorted(below)
        if not any(other != root and root in below[other] for other in below)
    )
    inside = frozenset(set(below).union(*below.values()))
    if len(inside) > MAX_FOLDERS:
        raise ConnectorContentError(
            "The chosen Wrike locations hold too many folders; choose smaller ones"
        )
    for folder in await read_folders(client, sorted(inside)):
        tree.folders[folder.id] = folder
    # Sharing comes from above too, when it is known to flow.
    asked = set(inside)
    for _ in range(MAX_DEPTH if tree.inherit else 0):
        above = sorted(
            {parent for folder in tree.folders.values() for parent in folder.parents} - asked
        )
        if not above:
            break
        asked.update(above)
        for folder in await read_folders(client, above):
            tree.folders[folder.id] = folder
    complete = len(below) == len(settings.locations) and inside <= set(tree.folders)
    return Scope(tree, account_id, roots, inside, complete)
