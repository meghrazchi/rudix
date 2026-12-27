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
  Full scan:         {"changes": str, "scope": str, "page_token": str}
  Folder traversal:  the same with {"folder_queue": [...], "current_folder": str|null}
  Delta sync:        {"changes": str, "scope": str}, where ``changes`` is the position in the
                     change log of the account; in a folder scope a changed folder is listed
                     again, so the keys of a traversal and "last" (no more changes) can follow
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.domains.connectors.providers.google_drive.client import (
    DriveClient,
    DriveTokenRejectedError,
)
from app.domains.connectors.providers.google_drive.normalizer import (
    NATIVE_EXPORT_MIME,
    SCRIPT_EXPORT_MIME,
    UNSUPPORTED_MIME_TYPES,
    _first_parent,
    is_google_folder,
    is_google_native,
    normalize_file,
    normalize_folder,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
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
_MAX_DEPTH = 100


def _get_root_folders(
    provider_source_id: str | None,
    credential: dict[str, Any],
) -> list[str] | None:
    """Return root folder IDs for folder-scoped sync, or None for full drive scan."""
    if provider_source_id:
        return [provider_source_id]
    folder_ids = credential.get("folder_ids")
    if isinstance(folder_ids, list) and folder_ids:
        return [str(f).strip() for f in folder_ids if str(f).strip()]
    return None


def _normalize_files(
    files: list[dict[str, Any]],
    *,
    org_uuid: UUID,
    conn_uuid: UUID,
    ext_src_uuid: UUID | None,
) -> list[NormalizedExternalItem]:
    items: list[NormalizedExternalItem] = []
    for file in files:
        if is_google_folder(file.get("mimeType")):
            items.append(
                normalize_folder(
                    file,
                    organization_id=org_uuid,
                    connection_id=conn_uuid,
                    external_source_id=ext_src_uuid,
                    sync_version=1,
                )
            )
        else:
            items.append(
                normalize_file(
                    file,
                    organization_id=org_uuid,
                    connection_id=conn_uuid,
                    external_source_id=ext_src_uuid,
                    sync_version=1,
                )
            )
    return items


def _scope_of(root_folders: list[str] | None, all_drives: bool) -> str:
    """What was chosen; the change log does not tell the content of a new choice."""
    return ",".join(sorted(root_folders or ["*"])) + ("+shared" if all_drives else "")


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
        root_folders = _get_root_folders(provider_source_id, decrypted_credential)
        all_drives = bool(decrypted_credential.get("include_shared_drives", False))
        state = dict(cursor)
        if not state.get("changes"):
            # Taken first, so that nothing that changes during the pass gets lost.
            state["changes"] = await client.start_of_changes()
            state["scope"] = _scope_of(root_folders, all_drives)

        # Resume an in-progress folder traversal even when no provider_source_id is present
        # (e.g. when the sync engine resumes from a checkpointed cursor).
        if root_folders or "folder_queue" in state:
            state.setdefault("folder_queue", list(root_folders or []))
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
        if not more:
            state = {"changes": state["changes"], "scope": state.get("scope"), "done": True}
        items = _normalize_files(
            files,
            org_uuid=UUID(organization_id),
            conn_uuid=UUID(connection_id),
            ext_src_uuid=UUID(external_source_id) if external_source_id else None,
        )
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
        """Incremental sync: what the change log of the account holds since the last pass."""
        root_folders = _get_root_folders(provider_source_id, decrypted_credential)
        all_drives = bool(decrypted_credential.get("include_shared_drives", False))
        scope = _scope_of(root_folders, all_drives)
        if not cursor.get("changes") or cursor.get("scope") != scope:
            return DeltaPage(full_pass_needed=True)
        client = self._client(decrypted_credential)
        state = {name: value for name, value in cursor.items() if name != "done"}
        gone: list[str] = []
        if state.get("current_folder") or state.get("folder_queue"):
            files = await self._next_of_folders(client, state, page_size)
        else:
            changes, state["changes"], state["last"] = await client.list_changes(
                token=str(state["changes"]),
                page_size=page_size,
                all_drives=all_drives or bool(root_folders),
            )
            if any(change["changeType"] == "drive" and change.get("removed") for change in changes):
                # Its files are not listed one by one.
                return DeltaPage(full_pass_needed=True)
            files, gone = await self._sort_changes(client, changes, root_folders)
            if root_folders:
                # The files in a folder that was moved here are no changes of their own.
                state["folder_queue"] = [
                    file["id"] for file in files if is_google_folder(file.get("mimeType"))
                ]
        items = _normalize_files(
            files,
            org_uuid=UUID(organization_id),
            conn_uuid=UUID(connection_id),
            ext_src_uuid=UUID(external_source_id) if external_source_id else None,
        )
        has_more = not state.get("last") or bool(
            state.get("current_folder") or state.get("folder_queue")
        )
        if not has_more:
            state = {"changes": state["changes"], "scope": scope}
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

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _sort_changes(
        self, client: DriveClient, changes: list[dict[str, Any]], root_folders: list[str] | None
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Files to keep, and ids of files that are deleted or outside the chosen folders."""
        files: dict[str, dict[str, Any]] = {}
        gone: dict[str, None] = {}
        places: dict[str, dict[str, Any] | None] = {}
        roots = set(root_folders or [])
        if "root" in roots:
            places["root"] = await client.place_of("root")
            roots.add(str((places["root"] or {}).get("id")))
        for change in changes:
            file_id = str(change.get("fileId") or "")
            if change["changeType"] != "file" or not file_id:
                continue
            file = change.get("file") or {}
            keep = not change.get("removed") and file.get("id") and not file.get("trashed")
            if keep and roots:
                keep = await self._is_below(client, file, roots, places)
            files.pop(file_id, None)
            gone.pop(file_id, None)
            if keep:
                files[file_id] = file
            else:
                gone[file_id] = None
        return list(files.values()), list(gone)

    async def _is_below(
        self,
        client: DriveClient,
        file: dict[str, Any],
        roots: set[str],
        places: dict[str, dict[str, Any] | None],
    ) -> bool:
        place: dict[str, Any] | None = file
        for _ in range(_MAX_DEPTH):
            parent = _first_parent(place or {})
            if parent is None or parent in roots:
                return parent is not None
            if parent not in places:
                places[parent] = await client.place_of(parent)
            place = places[parent]
        return False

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
        files, token = await self._list(
            client,
            state,
            query=f"'{folder}' in parents and trashed = false",
            page_size=page_size,
            all_drives=True,
        )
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

        content = await self._client(decrypted_credential).download(path, params)
        if not content:
            return None
        return content, f"{provider_item_id}{_mime_to_extension(stored)}", stored
