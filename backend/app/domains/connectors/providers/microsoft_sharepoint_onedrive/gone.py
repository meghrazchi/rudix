"""Which stored files are gone: deleted, closed to this account, or not chosen any more."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from urllib.parse import unquote

from app.domains.connectors.providers.microsoft_sharepoint_onedrive.files import is_deleted
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import GraphNotFoundError
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.scope import (
    Scope,
    split_composite_id,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.walk import GraphWalk
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    MissingItem,
)


def _path(item: dict[str, Any]) -> str:
    above = str((item.get("parentReference") or {}).get("path") or "")
    name = str(item.get("name") or "")
    return f"{unquote(above).rstrip('/')}/{name}" if above and name else ""


class GraphGone(GraphWalk):
    async def _find_gone(
        self, items: Sequence[MissingItem], scope: Scope, access_token: str
    ) -> set[str]:
        """An item that still exists inside the choice, or where that is unclear, stays."""
        sources, refused_sites = await self._sources_of(scope, access_token)
        folders: dict[str, str | None] = {}
        gone: set[str] = set()
        for missing in items:
            kind, parts = split_composite_id(missing.provider_item_id)
            if kind != "item" or len(parts) != 2:
                continue
            drive_id, item_id = parts
            item = await self._existing(access_token, drive_id, item_id)
            if item is None:
                gone.add(missing.provider_item_id)
                continue
            if f"drive:{drive_id}" in sources or refused_sites:
                continue
            chosen = [source for source in sources if source.startswith(f"folder:{drive_id}:")]
            for source in chosen:
                if source not in folders:
                    folder_id = source.rpartition(":")[2]
                    folder = await self._existing(access_token, drive_id, folder_id)
                    folders[source] = _path(folder) if folder else None
            if _is_outside(item, [folders[source] for source in chosen]):
                gone.add(missing.provider_item_id)
        return gone

    async def _existing(
        self, access_token: str, drive_id: str, item_id: str
    ) -> dict[str, Any] | None:
        try:
            item = await self._get_item(
                access_token=access_token, drive_id=drive_id, item_id=item_id
            )
        except (ConnectorPermissionError, GraphNotFoundError):
            return None
        return None if is_deleted(item) else item


def _is_outside(item: dict[str, Any], folders: list[str | None]) -> bool:
    """Below none of the folders. A folder that is gone (None) has nothing below it."""
    place = _path(item)
    if not place or "" in folders:
        return False
    return not any(f"{place}/".startswith(f"{folder}/") for folder in folders if folder)
