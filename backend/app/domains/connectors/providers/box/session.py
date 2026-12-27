"""What one adapter call works with: client, chosen folders, and access resolution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.box.access import item_access
from app.domains.connectors.providers.box.client import BoxClient
from app.domains.connectors.providers.box.collaborations import (
    Readers,
    read_collaborators,
)
from app.domains.connectors.providers.box.config import BoxConfig, is_box_id
from app.domains.connectors.providers.box.normalizer import SyncScope, normalize_entry
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

ITEM_FIELDS = (
    "type,id,name,sha1,size,etag,modified_at,owned_by,item_status,has_collaborations,file_version"
)


def ancestors(entry: dict[str, Any]) -> list[str]:
    """Folder ids above an item, outermost first, without the account root ``0``."""
    path = entry.get("path_collection")
    entries = path.get("entries") if isinstance(path, dict) else None
    if not isinstance(entries, list):
        raise ConnectorProviderUnavailableError("Box item has no folder path")
    ids = [str(item.get("id") if isinstance(item, dict) else "") for item in entries]
    if not all(is_box_id(item) for item in ids):
        raise ConnectorProviderUnavailableError("Box folder path is not valid")
    return [item for item in ids if item != "0"]


# Readers are wrapped in a tuple so that "unreadable" (None) can be remembered too.
FolderMemory = ScopedMemory[tuple[Readers]]


@dataclass
class Session:
    client: BoxClient
    config: BoxConfig
    scope: SyncScope
    memory: FolderMemory
    credential: dict[str, Any]
    run: str

    async def folder_readers(self, folder_id: str) -> Readers:
        key = (self.run, folder_id)
        if (known := self.memory.get(self.credential, key)) is not None:
            return known[0]
        readers = await read_collaborators(self.client, "folder", folder_id)
        self.memory.put(self.credential, key, (readers,))
        return readers

    async def item(
        self, kind: str, entry: dict[str, Any], chain: list[str]
    ) -> NormalizedExternalItem:
        """``chain`` is every folder above the item, outermost first."""
        folders = [*chain, str(entry["id"])] if kind == "folder" else chain
        levels = [await self.folder_readers(folder_id) for folder_id in folders]
        if kind == "file" and entry.get("has_collaborations") is not False:
            levels.append(await read_collaborators(self.client, "file", str(entry["id"])))
        root_id = next((item for item in folders if item in self.config.folder_ids), None)
        return normalize_entry(
            kind,
            entry,
            scope=self.scope,
            parent_id=chain[-1] if chain else None,
            root_id=root_id,
            access=item_access(levels, owner=entry.get("owned_by")),
            config=self.config,
        )
