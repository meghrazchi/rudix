"""Reads the chosen folders one page at a time and keeps the cursor's index current."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from app.domains.connectors.providers.dropbox import sharing
from app.domains.connectors.providers.dropbox.access import combine
from app.domains.connectors.providers.dropbox.client import DropboxApiError
from app.domains.connectors.providers.dropbox.normalizer import normalize, require, scope_of
from app.domains.connectors.providers.dropbox.session import Session
from app.domains.connectors.providers.dropbox.state import CHANGES, DONE, WALK, SyncState, path_key
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

_MAX_RESETS = 3


class Walker:
    def __init__(
        self,
        session: Session,
        cache: sharing.AccessCache,
        *,
        organization_id: str,
        connection_id: str,
    ) -> None:
        self.session = session
        self.client = session.client
        self.config = session.config
        self.cache = cache
        self.organization_id = UUID(organization_id)
        self.connection_id = UUID(connection_id)

    def new_state(self, *, full: bool) -> SyncState:
        return SyncState(
            config=self.config.fingerprint(),
            roots=len(self.config.folders),
            namespace=self.session.namespace,
            full=full,
        )

    def outdated(self, state: SyncState) -> bool:
        """The settings or the team root differ from what the cursor was built with."""
        return (state.config, state.namespace) != (
            self.config.fingerprint(),
            self.session.namespace,
        )

    def restart(self, state: SyncState) -> None:
        state.config, state.namespace = self.config.fingerprint(), self.session.namespace
        state.shared_folders = ""
        state.restart(roots=len(self.config.folders))

    async def begin_delta(self, state: SyncState) -> None:
        """Permission changes show in no file listing: compare before reading changes."""
        state.full, state.resets, state.root = False, 0, 0
        state.epoch = uuid4().hex
        if self.outdated(state) or await self._sharing_changed(state):
            self.restart(state)
        else:
            state.phase = CHANGES

    async def _sharing_changed(self, state: SyncState) -> bool:
        if await sharing.shared_folders_digest(self.client) != state.shared_folders:
            return True
        for scope, digest in state.scopes.items():
            if (await self._folder_access(state, scope)).digest() != digest:
                return True
        for file_id, digest in state.files.items():
            if (await sharing.file_access(self.client, file_id)).digest() != digest:
                return True
        return False

    async def step(self, state: SyncState, limit: int) -> list[NormalizedExternalItem]:
        """One provider page; sets ``state.phase`` to done after the last folder."""
        if state.phase == WALK and not state.shared_folders:
            state.shared_folders = await sharing.shared_folders_digest(self.client)
        cursor = state.cursors[state.root]
        try:
            answer = await self._list(self.config.folders[state.root], cursor, limit)
        except DropboxApiError as exc:
            # An expired cursor, or a folder that vanished while being read.
            if cursor and (exc.has("reset") or exc.has("not_found")):
                self._reset(state)
                return []
            if not exc.has("not_found"):
                raise
            if state.full:
                raise ConnectorPermissionError("A chosen Dropbox folder was not found") from exc
            self._next_root(state)
            return []
        entries, next_cursor = answer.get("entries"), require(answer, "cursor")
        if not isinstance(entries, list) or "has_more" not in answer:
            raise ConnectorProviderUnavailableError("Dropbox sent an incomplete page")
        items: dict[str, NormalizedExternalItem] = {}
        for entry in entries:
            item = await self._apply(state, entry)
            if item is not None:
                items[item.provider_item_id] = item
        state.cursors[state.root] = next_cursor
        if not answer["has_more"]:
            self._next_root(state)
        elif next_cursor == cursor:
            raise ConnectorProviderUnavailableError("Dropbox repeated a page cursor")
        return list(items.values())

    async def _list(self, folder: str, cursor: str | None, limit: int) -> dict[str, Any]:
        if cursor:
            return await self.client.rpc("files/list_folder/continue", {"cursor": cursor})
        return await self.client.rpc(
            "files/list_folder",
            {
                "path": folder,
                "recursive": True,
                "limit": min(max(limit, 1), 2000),
                "include_deleted": False,
                "include_has_explicit_shared_members": True,
                "include_mounted_folders": True,
                "include_non_downloadable_files": False,
            },
        )

    def _next_root(self, state: SyncState) -> None:
        state.root += 1
        if state.root >= state.roots:
            state.root, state.phase = 0, DONE

    def _reset(self, state: SyncState) -> None:
        state.resets += 1
        if state.resets > _MAX_RESETS:
            raise ConnectorProviderUnavailableError("Dropbox keeps resetting the listing")
        self.restart(state)

    async def _apply(
        self, state: SyncState, entry: Mapping[str, Any]
    ) -> NormalizedExternalItem | None:
        kind = require(entry, ".tag")
        key = path_key(require(entry, "path_lower"))
        if kind == "deleted":
            state.remove(state.index.at_or_below(key))
            return None
        item_id = require(entry, "id")
        mime_type = None
        if kind == "file":
            # A file now sits where something else was, possibly a whole folder.
            state.remove(state.index.at_or_below(key) - {item_id})
            mime_type = self._file_mime(entry)
            if mime_type is None:
                state.remove([item_id])
                return None
        elif kind == "folder":
            state.remove(state.index.at(key) - {item_id})
        else:
            raise ConnectorProviderUnavailableError("Dropbox sent an unknown entry type")
        item = normalize(
            entry,
            organization_id=self.organization_id,
            connection_id=self.connection_id,
            access=await self._access(state, entry),
            mime_type=mime_type,
        )
        state.keep(item_id, key)
        return item

    def _file_mime(self, entry: Mapping[str, Any]) -> str | None:
        size = entry.get("size")
        if not isinstance(size, int) or not 0 < size <= self.config.max_bytes:
            return None
        if entry.get("is_downloadable") is False or entry.get("symlink_info"):
            return None
        return self.config.mime_for(require(entry, "name"))

    async def _folder_access(self, state: SyncState, scope: str) -> ItemAccess:
        key = (str(self.organization_id), str(self.connection_id), state.epoch, scope)
        return await sharing.cached_folder_access(self.client, self.cache, key)

    async def _access(self, state: SyncState, entry: Mapping[str, Any]) -> ItemAccess:
        info = entry.get("sharing_info") or {}
        if info.get("no_access") or info.get("traverse_only"):
            return ItemAccess.unknown()
        scope = scope_of(entry)
        access = self.session.own_access
        if scope:
            access = await self._folder_access(state, scope)
            state.scopes.setdefault(scope, access.digest())
        item_id = entry["id"]
        if entry.get("has_explicit_shared_members") is not True:
            state.files.pop(item_id, None)
            return access
        own = await sharing.file_access(self.client, item_id)
        state.files[item_id] = own.digest()
        return combine(access, own)
