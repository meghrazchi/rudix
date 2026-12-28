"""Reads the change logs and sorts what they hold into files to keep and files that are gone.

A change shows the file as it is now, permissions included. When the sharing in a shared drive
changes, Google writes an entry for every file that inherits it. It does not promise that for My
Drive, and the files in a folder that was moved are no changes of their own, so the content of a
changed folder is listed again.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.google_drive.client import DriveClient
from app.domains.connectors.providers.google_drive.normalizer import _first_parent, is_google_folder
from app.domains.connectors.providers.google_drive.readers import rule_of
from app.domains.connectors.providers.google_drive.sources import MY_DRIVE
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

_MAX_DEPTH = 100
# Quiet logs read in one call of the adapter.
_LOGS_PER_CALL = 20
_ACCOUNT = ""


class FullPassNeededError(Exception):
    """The logs do not tell everything that changed."""


class ChangeLogs:
    def __init__(
        self, client: DriveClient, state: dict[str, Any], roots: list[str] | None, all_drives: bool
    ) -> None:
        self._client = client
        self._state = state
        self._roots = roots
        self._all_drives = all_drives
        # Folders that were asked for already: id -> parents and drive.
        self._places: dict[str, dict[str, Any] | None] = {}

    async def read(self, page_size: int) -> tuple[list[dict[str, Any]], list[str]]:
        """Files that changed, and ids of files that are gone. ``todo`` in the state names the
        logs that are not read to their end; it is empty after the last page. ``folder_queue``
        gets the folders whose content has to be listed again."""
        state = self._state
        # Copies: when this page fails, the engine asks again with the cursor it holds.
        state["drives"] = dict(state.get("drives") or {})
        todo = state["todo"] = list(state.get("todo") or [_ACCOUNT, *sorted(state["drives"])])
        files: list[dict[str, Any]] = []
        gone: list[str] = []
        for _ in range(_LOGS_PER_CALL):
            changes, last = await self._page(todo[0], page_size)
            if last:
                todo.pop(0)
            files, gone, state["folder_queue"] = await self._sort(changes)
            if files or gone or not todo:
                break
        return files, gone

    async def sort_listed(
        self, listed: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """The same for the content of a changed folder, which can be outside of what is chosen."""
        roots = await self._root_ids()
        files = [file for file in listed if await self._is_wanted(file, roots)]
        kept = {file["id"] for file in files}
        return files, [file["id"] for file in listed if file["id"] not in kept]

    async def _page(self, log: str, page_size: int) -> tuple[list[dict[str, Any]], bool]:
        drives = self._state["drives"]
        token = drives[log][0] if log else self._state["changes"]
        try:
            changes, following, last = await self._client.list_changes(
                token=str(token),
                page_size=page_size,
                all_drives=bool(log or self._all_drives or self._roots),
                drive_id=log,
            )
        except ConnectorPermissionError as exc:
            if not log:
                raise
            # The account is not a member of this shared drive any more.
            raise FullPassNeededError from exc
        except ConnectorContentError as exc:
            # Google does not know the position any more.
            raise FullPassNeededError from exc
        for change in changes:
            if change["changeType"] == "drive":
                self._check_drive(log, change)
        if log:
            drives[log] = [following, drives[log][1]]
        else:
            self._state["changes"] = following
        return changes, last

    def _check_drive(self, log: str, change: dict[str, Any]) -> None:
        """A change of a shared drive itself."""
        drives = self._state["drives"]
        drive_id = log or str(change.get("driveId") or "")
        known = drive_id in drives
        if change.get("removed"):
            # Its files are not listed one by one.
            if known or self._all_drives:
                raise FullPassNeededError
        elif not known:
            if self._all_drives:
                # The account is a member now; the files inside get no entries of their own.
                raise FullPassNeededError
        elif log and rule_of(change.get("drive") or {}) != drives[log][1]:
            # The restrictions of the drive decide about every file in it.
            raise FullPassNeededError

    async def _sort(
        self, changes: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[str], list[str]]:
        files: dict[str, dict[str, Any]] = {}
        gone: dict[str, None] = {}
        folders: dict[str, str | None] = {}
        # Folders in the trash, and what Google shows no more: that can have been a folder.
        lost: dict[str, None] = {}
        roots = await self._root_ids() if changes else set()
        for change in changes:
            file_id = str(change.get("fileId") or "")
            if change["changeType"] != "file" or not file_id or file_id in self._state["drives"]:
                continue
            for found in (files, gone, folders, lost):
                found.pop(file_id, None)
            # ``removed`` with a file: it left this log, but the account can still open it.
            file = change.get("file") or {}
            is_folder = is_google_folder(file.get("mimeType"))
            if not file or (is_folder and file.get("trashed")):
                lost[file_id] = None
                if file and await self._is_wanted({**file, "trashed": False}, roots):
                    # The files in it cannot be listed one by one.
                    raise FullPassNeededError
            elif is_folder and (roots or not file.get("driveId")):
                folders[file_id] = _first_parent(file)
            if await self._is_wanted(file, roots):
                files[file_id] = file
            else:
                gone[file_id] = None
        if roots and (folders or lost):
            folders = await self._with_roots(roots, folders, lost)
        # A folder below another one of them is reached through that one.
        again = [folder for folder, parent in folders.items() if parent not in folders]
        return list(files.values()), list(gone), again

    async def _root_ids(self) -> set[str]:
        roots = set(self._roots or [])
        if MY_DRIVE in roots:
            roots.add(str((await self._place(MY_DRIVE) or {}).get("id")))
        return roots

    async def _with_roots(
        self, roots: set[str], folders: dict[str, str | None], lost: dict[str, None]
    ) -> dict[str, str | None]:
        """New sharing of a chosen folder, or of one above it, counts for everything in it, and
        Google promises entries for the files below in shared drives only. The chosen folder is
        listed then, and not all that is in the one above."""
        found: dict[str, str | None] = {}
        above: set[str] = set()
        for root in sorted(roots):
            place: str | None = root
            for _ in range(_MAX_DEPTH):
                if place is None or place in folders:
                    break
                if place in lost:
                    raise FullPassNeededError
                place = _first_parent(await self._place(place) or {})
            if place in folders:
                found[root] = None
                above.add(str(place))
        return {name: up for name, up in folders.items() if name not in above} | found

    async def _place(self, folder_id: str) -> dict[str, Any] | None:
        if folder_id not in self._places:
            self._places[folder_id] = await self._client.place_of(folder_id)
        return self._places[folder_id]

    async def _is_wanted(self, file: dict[str, Any], roots: set[str]) -> bool:
        if not file.get("id") or file.get("trashed"):
            return False
        if roots:
            return await self._is_below(file, roots)
        return self._all_drives or not file.get("driveId")

    async def _is_below(self, file: dict[str, Any], roots: set[str]) -> bool:
        place: dict[str, Any] | None = file
        for _ in range(_MAX_DEPTH):
            parent = _first_parent(place or {})
            if parent is None or parent in roots:
                return parent is not None
            place = await self._place(parent)
        return False
