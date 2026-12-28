"""What one call reads around a card: folders, readers, and group members.

A ``Reader`` lives for one call of the adapter, so nothing is kept between connections and a
download always sees the permissions of that moment.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.guru.access import (
    PRIVATE,
    TEAM_SHARES,
    collection_groups,
    folder_groups,
    person,
    shared_with,
    team_access,
)
from app.domains.connectors.providers.guru.client import GuruClient, GuruNotFoundError
from app.domains.connectors.providers.guru.config import Settings
from app.domains.connectors.providers.guru.normalizer import collection_of
from app.domains.connectors.providers.guru.registration import ID_PATTERN
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# What may fail for one record without saying anything about the others.
UNREADABLE = (ConnectorPermissionError, ConnectorContentError)
MAX_DEPTH = 10

Members = tuple[AccessPrincipal, ...]


def valid_id(value: object) -> str | None:
    """An id that can go into a path."""
    text = str(value or "")
    return text if re.fullmatch(ID_PATTERN, text) else None


def wanted(card: Mapping[str, Any], settings: Settings) -> bool:
    """A published card of a chosen collection."""
    if card.get("archived") is True or collection_of(card)[0] not in settings.collections:
        return False
    return not settings.verified_only or card.get("verificationState") == "TRUSTED"


class Reader:
    def __init__(self, client: GuruClient) -> None:
        self.client = client
        self._collections: dict[str, frozenset[str] | None] = {}
        self._folders: dict[str, frozenset[str]] = {}
        self._parents: dict[str, dict[str, Any] | None] = {}
        self._members: dict[str, Members | None] = {}

    async def require_collections(self, settings: Settings) -> None:
        """At least one chosen collection can be seen; without any the user lost the access.

        One that was deleted must not stop the others for good. Going on without it is safe:
        a missing card is read by id before it is removed.
        """
        visible = {str(row.get("id")) for row in await self.client.rows("/collections")}
        if not settings.collections & visible:
            raise ConnectorPermissionError(
                "None of the chosen Guru collections is visible to this user any more. "
                "Restore the access or choose other collections."
            )

    async def card(self, card_id: str) -> dict[str, Any]:
        card = await self.client.record(f"/cards/{card_id}/extended")
        if card.get("id") != card_id:
            raise ConnectorProviderUnavailableError("Guru answered with another card.")
        return card

    async def folders(self, card: Mapping[str, Any]) -> list[dict[str, Any]]:
        given = card.get("boards")
        if not isinstance(given, list):
            try:
                given = await self.client.rows(f"/cards/{card['id']}/folders")
            except UNREADABLE:
                return []
        return [
            folder
            for folder in given
            if isinstance(folder, dict) and valid_id(folder.get("id")) and not folder.get("removed")
        ]

    async def paths(self, folders: list[dict[str, Any]]) -> list[str]:
        return sorted({path for folder in folders if (path := await self._path(folder))})

    async def _path(self, folder: dict[str, Any]) -> str:
        names: list[str] = []
        current: dict[str, Any] | None = folder
        for _ in range(MAX_DEPTH):
            if current is None or current.get("home"):
                break
            if title := str(current.get("title") or "").strip():
                names.insert(0, title)
            folder_id = valid_id(current.get("id"))
            current = await self._parent(folder_id) if folder_id else None
        return " / ".join(names)

    async def _parent(self, folder_id: str) -> dict[str, Any] | None:
        if folder_id not in self._parents:
            try:
                self._parents[folder_id] = await self.client.record(f"/folders/{folder_id}/parent")
            except UNREADABLE:
                self._parents[folder_id] = None
        return self._parents[folder_id]

    async def access(self, card: Mapping[str, Any], folders: list[dict[str, Any]]) -> ItemAccess:
        """``card`` comes with its collaborators when it is private."""
        share = card.get("shareStatus")
        collection_id = valid_id(collection_of(card)[0])
        if collection_id is None or share not in (*TEAM_SHARES, PRIVATE):
            return ItemAccess.unknown()
        groups = await self._collection_groups(collection_id)
        if share == PRIVATE:
            return await self._private_access(card, groups)
        more: set[str] = set()
        for folder in folders:
            more |= await self._folder_groups(str(folder["id"]))
        return team_access(groups or (), more)

    async def _private_access(
        self, card: Mapping[str, Any], groups: frozenset[str] | None
    ) -> ItemAccess:
        if groups is None:
            return ItemAccess.unknown()
        people, shared_groups = shared_with(card)
        for group in sorted(shared_groups):
            people |= {member.provider_id for member in await self.members(group) or ()}
        allowed: dict[str, AccessPrincipal] = {}
        for group in sorted(groups):
            allowed |= {member.provider_id: member for member in await self.members(group) or ()}
        return ItemAccess.restricted(allowed[name] for name in people if name in allowed)

    async def _collection_groups(self, collection_id: str) -> frozenset[str] | None:
        if collection_id not in self._collections:
            try:
                rows = await self.client.rows(f"/collections/{collection_id}/groups")
                self._collections[collection_id] = collection_groups(rows)
            except UNREADABLE:
                self._collections[collection_id] = None
        return self._collections[collection_id]

    async def _folder_groups(self, folder_id: str) -> frozenset[str]:
        if folder_id not in self._folders:
            try:
                path = f"/folders/{folder_id}/effectivepermissions"
                self._folders[folder_id] = folder_groups(await self.client.record(path))
            except UNREADABLE:
                self._folders[folder_id] = frozenset()
        return self._folders[folder_id]

    async def members(self, group_id: str) -> Members | None:
        """None when the group cannot be read, nobody when it is gone."""
        if group_id not in self._members:
            found: Members | None = None
            if checked := valid_id(group_id):
                try:
                    rows = await self.client.rows(f"/groups/{checked}/members")
                    found = tuple(m for row in rows if (m := person(row.get("user"))))
                except GuruNotFoundError:
                    found = ()
                except UNREADABLE:
                    pass
            self._members[group_id] = found
        return self._members[group_id]
