"""Google Drive connector adapter.

Implements the ConnectorProviderAdapter contract using the Google Drive API v3.

Credential dict shape (OAuth2, stored in decrypted_credential):
    {
        "auth_type": "oauth2",
        "access_token": "<token>",
        "refresh_token": "<token>",         # optional
        "folder_ids": ["folder_id_1"],      # optional – root folders to sync recursively
        "include_shared_drives": true,      # optional – default False
    }

provider_source_id: a folder ID for scoped recursive sync, or None for full drive scan.

Cursor shapes:
  Full scan:         {"changes": str, "drives": {...}, "scope": str, "account": str,
                     "page_token": str}
  Folder traversal:  the same with {"folder_queue": [...], "current_folder": str|null}
  Delta sync:        {"changes", "drives", "scope", "account"}, see ``positions``. In a
                     folder scope a changed folder is listed again, so the keys of a traversal
                     and "todo" (logs that are not read to their end) can follow
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.google_drive import positions
from app.domains.connectors.providers.google_drive.changes import (
    ChangeLogs,
    FullPassNeededError,
)
from app.domains.connectors.providers.google_drive.client import (
    DriveClient,
    DriveNotFoundError,
    DriveTokenRejectedError,
)
from app.domains.connectors.providers.google_drive.directory import read_groups
from app.domains.connectors.providers.google_drive.normalizer import (
    NATIVE_EXPORT_MIME,
    SCRIPT_EXPORT_MIME,
    UNSUPPORTED_MIME_TYPES,
    is_google_folder,
    is_google_native,
    normalize_file,
    normalize_folder,
)
from app.domains.connectors.providers.google_drive.readers import Readers
from app.domains.connectors.providers.google_drive.sources import source_page
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    SourcePage,
)

_MIME_TO_EXTENSION: dict[str, str] = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
}


def _mime_to_extension(mime_type: str) -> str:
    return _MIME_TO_EXTENSION.get(mime_type, ".bin")


_DEFAULT_TIMEOUT = 30.0
# Files of shared drives can need one more request each to read their permissions.
_MAX_PAGE_SIZE = 100
_ID = re.compile(r"[\w-]{1,200}")
# Cursors from before the readers were reported do not count: one full pass reads them.
_SCOPE_VERSION = "2:"


def _get_root_folders(
    provider_source_id: str | None,
    credential: dict[str, Any],
) -> list[str] | None:
    """Return root folder IDs for folder-scoped sync, or None for full drive scan."""
    if provider_source_id:
        return [_checked(provider_source_id)]
    folder_ids = credential.get("folder_ids")
    if isinstance(folder_ids, list) and folder_ids:
        return [_checked(str(f).strip()) for f in folder_ids if str(f).strip()] or None
    return None


def _checked(folder_id: str) -> str:
    if _ID.fullmatch(folder_id) is None:
        raise ConnectorPermissionError("A chosen Google Drive folder is not valid. Choose again.")
    return folder_id


async def _normalize_files(
    files: list[dict[str, Any]],
    readers: Readers,
    *,
    organization_id: str,
    connection_id: str,
    external_source_id: str | None,
) -> list[NormalizedExternalItem]:
    items: list[NormalizedExternalItem] = []
    for file in files:
        normalize = normalize_folder if is_google_folder(file.get("mimeType")) else normalize_file
        items.append(
            normalize(
                file,
                organization_id=UUID(organization_id),
                connection_id=UUID(connection_id),
                external_source_id=UUID(external_source_id) if external_source_id else None,
                sync_version=1,
                access=await readers.of(file),
            )
        )
    return items


def _scope_of(root_folders: list[str] | None, all_drives: bool) -> str:
    """What was chosen; the change log does not tell the content of a new choice."""
    chosen = ",".join(sorted(root_folders or ["*"])) + ("+shared" if all_drives else "")
    return f"{_SCOPE_VERSION}{chosen}"


class GoogleDriveConnectorAdapter(ConnectorProviderAdapter):
    """Google Drive adapter: full sync + delta sync, recursive folder traversal, shared drives."""

    def __init__(self, *, timeout: float = _DEFAULT_TIMEOUT) -> None:
        self._timeout = timeout

    def _client(self, credential: dict[str, Any]) -> DriveClient:
        return DriveClient(str(credential.get("access_token") or ""), timeout=self._timeout)

    # ------------------------------------------------------------------
    # ConnectorProviderAdapter contract
    # ------------------------------------------------------------------

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        """Full sync: list all non-trashed files/folders, optionally scoped to a folder tree."""
        if cursor.get("done"):
            # The empty last page: this cursor is where the next delta starts.
            return ItemPage(items=[], next_cursor=None, has_more=False)
        client = self._client(decrypted_credential)
        page_size = min(page_size, _MAX_PAGE_SIZE)
        root_folders = _get_root_folders(provider_source_id, decrypted_credential)
        all_drives = bool(decrypted_credential.get("include_shared_drives", False))
        state = dict(cursor)
        if not state.get("changes"):
            await positions.begin(client, state, root_folders, all_drives)
            state["scope"] = _scope_of(root_folders, all_drives)
        if positions.LOOKING_UP in state:
            await positions.look_up_drives(client, state)
            return ItemPage(items=[], next_cursor=state, has_more=True)

        if root_folders or "folder_queue" in state:
            state.setdefault("folder_queue", root_folders)
            files = await self._next_of_folders(client, state, page_size)
            more = bool(state.get("current_folder") or state["folder_queue"])
        else:
            files, state["page_token"] = await self._list(
                client,
                state,
                query="trashed = false",
                page_size=page_size,
                all_drives=all_drives,
                corpora="allDrives" if all_drives else "",
            )
            more = bool(state["page_token"])
        items = await _normalize_files(
            files,
            Readers(client, positions.rules(state)),
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
        )
        if not more:
            state = {"drives": {}, **positions.kept(state), "done": True}
        return ItemPage(items=items, next_cursor=state, has_more=True)

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        """Incremental sync: what the change logs hold since the last pass."""
        root_folders = _get_root_folders(provider_source_id, decrypted_credential)
        all_drives = bool(decrypted_credential.get("include_shared_drives", False))
        scope = _scope_of(root_folders, all_drives)
        if not cursor.get("changes") or cursor.get("scope") != scope:
            return DeltaPage(full_pass_needed=True)
        client = self._client(decrypted_credential)
        page_size = min(page_size, _MAX_PAGE_SIZE)
        state = {name: value for name, value in cursor.items() if name != "done"}
        if "todo" not in state and await positions.is_of_other_account(client, state):
            return DeltaPage(full_pass_needed=True)
        logs = ChangeLogs(client, state, root_folders, all_drives)
        if state.get("current_folder") or state.get("folder_queue"):
            listed = await self._next_of_folders(client, state, page_size)
            files, gone = await logs.sort_listed(listed)
        else:
            try:
                files, gone = await logs.read(page_size)
            except FullPassNeededError:
                return DeltaPage(full_pass_needed=True)
        items = await _normalize_files(
            files,
            Readers(client, positions.rules(state)),
            organization_id=organization_id,
            connection_id=connection_id,
            external_source_id=external_source_id,
        )
        has_more = bool(state["todo"] or state.get("current_folder") or state.get("folder_queue"))
        if not has_more:
            state = positions.kept(state)
        return DeltaPage(
            items=[
                *(DeltaItem(provider_item_id=file_id, is_deleted=True) for file_id in gone),
                *(
                    DeltaItem(provider_item_id=item.provider_item_id, is_deleted=False, item=item)
                    for item in items
                ),
            ],
            next_cursor=state,
            has_more=has_more,
        )

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """My Drive, shared drives, and folders."""
        client = self._client(decrypted_credential)
        return await source_page(client, query=query, cursor=cursor, page_size=page_size)

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        """Needs the optional scopes and an administrator; without them groups stay empty."""
        scopes = decrypted_credential.get("scopes") or []
        return await read_groups(self._client(decrypted_credential), group_ids, scopes)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _next_of_folders(
        self, client: DriveClient, state: dict[str, Any], page_size: int
    ) -> list[dict[str, Any]]:
        """One page of one folder; its sub-folders join the queue in ``state``.

        The cursor carries the traversal across calls, so the sync engine can stop and go on in
        the middle of a tree.
        """
        queue = list(state.get("folder_queue") or [])
        folder = state.get("current_folder")
        if not folder and queue:
            folder, state["page_token"] = queue.pop(0), None
        if not folder:
            return []
        try:
            files, token = await self._list(
                client,
                state,
                query=f"'{folder}' in parents and trashed = false",
                page_size=page_size,
                all_drives=True,
            )
        except DriveNotFoundError:
            # Deleted or closed since it was found; the others go on.
            files, token = [], None
        queue += [file["id"] for file in files if is_google_folder(file.get("mimeType"))]
        state.update(current_folder=folder if token else None, folder_queue=queue, page_token=token)
        return files

    async def _list(
        self, client: DriveClient, state: dict[str, Any], *, corpora: str = "", **kwargs: Any
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of a list. A page token lives for some hours only: once per pass, a list
        with a token that got too old starts again."""
        token = state.get("page_token") or None
        try:
            return await client.list_files(page_token=token, corpora=corpora, **kwargs)
        except DriveTokenRejectedError:
            if state.get("restarted"):
                raise
            state["restarted"] = True
            return await client.list_files(page_token=None, corpora=corpora, **kwargs)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        """Download raw bytes for a Drive file.

        Google-native formats are exported to a supported target MIME type. Folders, shortcuts,
        and files Rudix cannot read return None without a download.
        Returns (content_bytes, filename, resolved_mime_type).
        """
        if not mime_type or mime_type in UNSUPPORTED_MIME_TYPES or is_google_folder(mime_type):
            return None

        if is_google_native(mime_type):
            asked = NATIVE_EXPORT_MIME[mime_type]
            stored = "application/json" if asked == SCRIPT_EXPORT_MIME else asked
            path, params = f"{provider_item_id}/export", {"mimeType": asked}
        elif mime_type in _MIME_TO_EXTENSION:
            stored = mime_type
            path, params = provider_item_id, {"alt": "media", "supportsAllDrives": "true"}
        else:
            return None

        client = self._client(decrypted_credential)
        content = await client.download(path, params)
        if not content:
            return None
        # Asked after the text was read, so that a text never goes to readers it was closed to.
        file = await client.readers_of(provider_item_id)
        access = ItemAccess.unknown() if file is None else await Readers(client).of(file)
        name = f"{provider_item_id}{_mime_to_extension(stored)}"
        return Download(content, name, stored, access)
