"""Which items a full pass did not see are really gone.

Coda lists the docs of a folder by their latest activity, which is also a view. A doc that somebody
opens while the pages of that list are read can slip past, so every missing item is asked for by
id. What Coda does not answer clearly stays.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from app.domains.connectors.providers.coda.client import (
    CodaClient,
    CodaDeniedError,
    CodaMissingError,
    CodaRefusedError,
    workspace_of_key,
)
from app.domains.connectors.providers.coda.config import PAGE_ITEM, ROW_ITEM, Settings
from app.domains.connectors.providers.coda.normalizer import Column, row_text
from app.domains.connectors.providers.coda.reader import checked_id, read_table_columns
from app.domains.connectors.providers.coda.walker import (
    ROW_TABLE_TYPES,
    Memory,
    is_over_the_size_limit,
    workspace_id_of,
)
from app.domains.connectors.services.provider_adapter import MissingItem

# Folders looked at in one call when the worker does not remember them from the listing.
MAX_FOLDER_LOOKS = 60
_CLOSED = (CodaMissingError, CodaDeniedError)


class Presence:
    """Lives for one call, so a doc, a table, and the folders are asked for once."""

    def __init__(
        self,
        client: CodaClient,
        credential: dict[str, Any],
        settings: Settings,
        memory: Memory,
    ) -> None:
        self._client = client
        self._credential = credential
        self._settings = settings
        self._memory = memory
        self._folders_read = False
        self._folders: frozenset[str] | None = None
        self._docs: dict[str, bool] = {}
        self._tables: dict[tuple[str, str], tuple[Column, ...] | None] = {}

    async def gone(self, items: Sequence[MissingItem]) -> set[str]:
        self._workspace = self._settings.workspace_id or await workspace_of_key(self._client)
        return {
            item.provider_item_id for item in items if await self._is_gone(item.provider_item_id)
        }

    async def _is_gone(self, item_id: str) -> bool:
        page = re.fullmatch(PAGE_ITEM, item_id)
        row = re.fullmatch(ROW_ITEM, item_id)
        found = page or row
        if found is None or (row and not self._settings.include_rows):
            return True
        try:
            if await self._doc_is_gone(found[1]):
                return True
            if page:
                body = await self._client.get(f"docs/{page[1]}/pages/{page[2]}")
                return body.get("contentType") != "canvas"
            return await self._row_is_gone(*found.groups())
        except _CLOSED:
            return True
        except CodaRefusedError:
            return False

    async def _doc_is_gone(self, doc_id: str) -> bool:
        """Deleted, closed, or not one of the chosen docs any more."""
        if doc_id not in self._docs:
            try:
                self._docs[doc_id] = not await self._is_chosen(doc_id)
            except _CLOSED:
                self._docs[doc_id] = True
        return self._docs[doc_id]

    async def _is_chosen(self, doc_id: str) -> bool:
        entry = await self._client.get(f"docs/{doc_id}")
        if workspace_id_of(entry) != self._workspace or is_over_the_size_limit(entry):
            return False
        if f"doc:{doc_id}" in self._settings.sources:
            return True
        given = entry.get("folder")
        folder = given.get("id") if isinstance(given, dict) else entry.get("folderId")
        if not folder:
            raise CodaRefusedError("Coda did not name the folder of a doc.")
        if f"folder:{folder}" in self._settings.sources:
            return True
        return folder in await self._chosen_folders()

    async def _chosen_folders(self) -> frozenset[str]:
        """The chosen folders with all folders below them; an error when they are not all known."""
        if not self._folders_read:
            self._folders_read = True
            key = self._settings.fingerprint()
            self._folders = self._memory.folders.get(self._credential, key)
            if self._folders is None:
                self._folders = await self._read_folders()
                if self._folders is not None:
                    self._memory.folders.put(self._credential, key, self._folders)
        if self._folders is None:
            raise CodaRefusedError("The chosen Coda folders are not all known.")
        return self._folders

    async def _read_folders(self) -> frozenset[str] | None:
        waiting = [s.removeprefix("folder:") for s in self._settings.sources if s[:7] == "folder:"]
        found: set[str] = set()
        looks = 0
        try:
            while waiting:
                folder = waiting.pop()
                if folder in found:
                    continue
                token: str | None = None
                try:
                    await self._client.get(f"folders/{folder}")
                    found.add(folder)
                    while True:
                        if looks == MAX_FOLDER_LOOKS:
                            return None
                        looks += 1
                        await self._client.wait_for_list()
                        path = f"folders/{folder}/children"
                        entries, token = await self._client.page(path, {}, token)
                        waiting += [
                            checked_id(entry.get("id"))
                            for entry in entries
                            if entry.get("visibility") == "visible"
                        ]
                        if token is None:
                            break
                except _CLOSED:
                    continue
        except CodaRefusedError:
            return None
        return frozenset(found)

    async def _row_is_gone(self, doc_id: str, table_id: str, row_id: str) -> bool:
        path = f"docs/{doc_id}/tables/{table_id}"
        key = (doc_id, table_id)
        if key not in self._tables:
            try:
                table = await self._client.get(path)
                is_read = table.get("tableType") in ROW_TABLE_TYPES
                self._tables[key] = (
                    await read_table_columns(self._client, doc_id, table_id) if is_read else None
                )
            except _CLOSED:
                self._tables[key] = None
        columns = self._tables[key]
        if columns is None:
            return True
        row = await self._client.get(f"{path}/rows/{row_id}", {"valueFormat": "simpleWithArrays"})
        # Rows without values are not synced.
        return row_text("", "", columns, row) is None
