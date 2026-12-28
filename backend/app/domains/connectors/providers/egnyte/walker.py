"""Lists folders and reads events, one request per step, and keeps the cursor current."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.egnyte.changes import apply_event
from app.domains.connectors.providers.egnyte.client import (
    EgnyteClient,
    EgnyteNotFoundError,
    folder_path,
)
from app.domains.connectors.providers.egnyte.config import EgnyteConfig
from app.domains.connectors.providers.egnyte.normalizer import (
    FILE,
    is_shared,
    normalize_file,
    normalize_folder,
    require,
    require_id,
)
from app.domains.connectors.providers.egnyte.people import People
from app.domains.connectors.providers.egnyte.state import Frame, SyncState
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    DeltaItem,
)

PAGE = 200
_EVENT_PAGE = 100
_EVENT_TYPES = "file_system|permission_change"
_MAX_RESTARTS = 3
_MAX_PENDING = 10_000
# Fewer event pages or marked folders than this are always followed.
_MIN_CHANGES = 20
# The engine ends a run after many pages without an item, so a very long list of events that
# concern other folders becomes a full pass before that.
_MAX_EVENT_PAGES = 500


def _whole(answer: Mapping[str, Any], name: str) -> int:
    value = answer.get(name)
    if type(value) is not int or value < 0:
        raise ConnectorProviderUnavailableError(f"Egnyte sent no {name}")
    return value


def _rows(answer: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    rows = answer.get(name) or []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ConnectorProviderUnavailableError("Egnyte sent an unexpected list")
    return rows


class Walker:
    def __init__(
        self,
        client: EgnyteClient,
        config: EgnyteConfig,
        people: People,
        *,
        organization_id: str,
        connection_id: str,
    ) -> None:
        self.client = client
        self.config = config
        self.people = people
        self.scope = {
            "organization_id": UUID(organization_id),
            "connection_id": UUID(connection_id),
        }

    async def new_state(self) -> SyncState:
        """The event position comes first, so nothing that happens meanwhile is missed."""
        answer = await self.client.require("/pubapi/v1/events/cursor")
        return SyncState(
            config=self.config.fingerprint(),
            event=_whole(answer, "latest_event_id"),
            pending=[Frame(folder, deep=True) for folder in reversed(self.config.folders)],
        )

    # -- events ------------------------------------------------------------------------

    async def read_events(self, state: SyncState) -> list[DeltaItem]:
        """One page of events. Without more events the folders to list again are known."""
        try:
            answer = await self.client.get(
                "/pubapi/v2/events",
                {"id": state.event, "type": _EVENT_TYPES, "count": _EVENT_PAGE},
            )
        except EgnyteNotFoundError:
            # Egnyte keeps events for a limited time and this position is no longer there.
            self._give_up(state)
            return []
        if answer is None:
            state.reading, state.done = False, not state.pending
            return []
        position = _whole(answer, "latest_id")
        if position <= state.event:
            raise ConnectorProviderUnavailableError("Egnyte repeated a page of events")
        gone: dict[str, DeltaItem] = {}
        for event in _rows(answer, "events"):
            if file_id := apply_event(state, event):
                gone[file_id] = DeltaItem(provider_item_id=f"{FILE}{file_id}", is_deleted=True)
        state.event = position
        state.event_pages += 1
        state.removed += len(gone)
        if is_too_much_missing(state.removed, state.files):
            # The full pass has a guard against removing too much at once.
            self._give_up(state)
            return []
        most = max(_MIN_CHANGES, state.folders)
        if state.event_pages > min(most, _MAX_EVENT_PAGES) or len(state.pending) > most:
            # Listing everything takes fewer requests than following the changes.
            self._give_up(state)
        return list(gone.values())

    @staticmethod
    def _give_up(state: SyncState) -> None:
        state.reading, state.pending = False, []
        state.stale = state.done = True

    # -- folders -----------------------------------------------------------------------

    async def list_step(self, state: SyncState) -> list[DeltaItem]:
        """One page of the folder on top. A file that is not wanted is reported as removed:
        it may have been synced before it was renamed or grew."""
        frame = state.pending[-1]
        try:
            answer = await self._list(frame)
        except EgnyteNotFoundError:
            # Gone, or moved meanwhile: a later event tells where to.
            self._finish(state)
            return []
        if answer.get("is_folder") is False:
            # A file has the path that a folder had when the event was written.
            self._finish(state)
            return []
        path, folder_id = require(answer, "path"), require_id(answer, "folder_id")
        is_root = folder_id in self.config.folders
        if is_root:
            # Later names come from the events only: those not read yet still use the old one.
            state.paths.setdefault(folder_id, path)
        if not is_shared(path):
            # Private folders are never read, also when a chosen folder was moved there.
            self._finish(state)
            return []
        folders, files = _rows(answer, "folders"), _rows(answer, "files")
        ids = [require_id(row, "folder_id") for row in folders]
        file_ids = [require_id(row, "group_id") for row in files]
        total = _whole(answer, "total_count")
        received = len(folders) + len(files)
        if self._moved_on(frame, total, received, {*ids, *file_ids}):
            frame.restart()
            if frame.restarts > _MAX_RESTARTS:
                raise ConnectorProviderUnavailableError("An Egnyte folder keeps changing")
            return []
        access = await self.people.folder_access(answer.get("permissions"))
        scope: dict[str, Any] = {**self.scope, "access": access, "base_url": self.config.base_url}
        changes: dict[str, DeltaItem] = {}
        if frame.offset == 0:
            folder = normalize_folder(answer, is_root=is_root, **scope)
            changes[folder.provider_item_id] = DeltaItem(folder.provider_item_id, item=folder)
        for row in files:
            item_id = f"{FILE}{row['group_id']}"
            mime = self._wanted(row)
            item = (
                normalize_file(row, folder_id=folder_id, mime_type=mime, **scope) if mime else None
            )
            changes[item_id] = DeltaItem(item_id, is_deleted=item is None, item=item)
        self._advance(state, frame, total, ids, file_ids)
        return list(changes.values())

    async def _list(self, frame: Frame) -> dict[str, Any]:
        by_path = frame.ref.startswith("/")
        path = folder_path(frame.ref) if by_path else f"/pubapi/v1/fs/ids/folder/{frame.ref}"
        params = {
            "list_content": "true",
            "count": PAGE,
            "offset": frame.offset,
            "sort_by": "name",
            "sort_direction": "ascending",
        }
        try:
            return await self.client.require(path, {**params, "perms": "true"})
        except EgnyteNotFoundError:
            raise
        except ConnectorPermissionError:
            # The folder can be listed but its permissions cannot be read: its files are closed.
            return await self.client.require(path, params)

    @staticmethod
    def _moved_on(frame: Frame, total: int, received: int, ids: set[str]) -> bool:
        """The folder changed between two pages, so a file may have slipped through."""
        if received == 0:
            return total > 0
        if frame.total is not None and frame.total != total:
            return True
        return bool(frame.last) and ids.isdisjoint(frame.last)

    def _wanted(self, row: Mapping[str, Any]) -> str | None:
        size = row.get("size")
        if type(size) is int and not 0 < size <= self.config.max_bytes:
            return None
        return self.config.mime_for(require(row, "name"))

    def _advance(
        self, state: SyncState, frame: Frame, total: int, ids: list[str], file_ids: list[str]
    ) -> None:
        received = len(ids) + len(file_ids)
        at = len(state.pending) - 1
        if frame.offset + received >= total:
            state.pending.pop()
        else:
            # The last entry is asked for again, to notice when the list shifted. The folder
            # stays on top until its last page was read.
            frame.total = total
            frame.last = [*ids[-1:], *file_ids[-1:]] if received > 1 else []
            frame.offset += max(1, received - 1)
        if frame.deep:
            known = {other.ref for other in state.pending}
            state.pending[at:at] = [
                Frame(ref, deep=True) for ref in reversed(ids) if ref not in known
            ]
            if len(state.pending) > _MAX_PENDING:
                raise ConnectorPermissionError(
                    "The chosen Egnyte folders have too many subfolders; choose smaller ones"
                )
        state.done = not state.pending

    @staticmethod
    def _finish(state: SyncState) -> None:
        state.pending.pop()
        state.done = not state.pending
