"""What an admin can choose from: My Drive, shared drives, and folders, by name."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.google_drive.client import DriveClient
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import SourcePage

MY_DRIVE = "root"
_MY_DRIVE_NAME = "My Drive"
_FOLDERS = "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
_DRIVES_STEP, _FOLDERS_STEP = "drives:", "folders:"


def _quoted(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


async def source_page(
    client: DriveClient, *, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """The drives first, then the top folders of My Drive, or every folder with that name."""
    text = " ".join((query or "").split())[:200]
    named = f"name contains {_quoted(text)}" if text else ""
    size = max(1, min(page_size, 100))
    if cursor and cursor.startswith(_FOLDERS_STEP):
        return await _folders(client, named, cursor.removeprefix(_FOLDERS_STEP), size)
    token = (cursor or "").removeprefix(_DRIVES_STEP)
    drives, following = await client.list_drives(query=named, page_token=token or None, size=size)
    sources = [_source(drive, "shared_drive", str(drive["id"])) for drive in drives]
    if not token and text.lower() in _MY_DRIVE_NAME.lower():
        url = "https://drive.google.com/drive/my-drive"
        sources.insert(0, ExternalSource(MY_DRIVE, _MY_DRIVE_NAME, "drive", url=url))
    return SourcePage(sources, f"{_DRIVES_STEP}{following}" if following else _FOLDERS_STEP)


async def _folders(client: DriveClient, named: str, token: str, size: int) -> SourcePage:
    where = named or f"'{MY_DRIVE}' in parents"
    folders, following = await client.find_folders(
        query=f"{where} and {_FOLDERS}", page_token=token or None, size=size
    )
    drives: dict[str, str] = {}
    sources = []
    for folder in folders:
        name = _name(folder)
        if drive_id := str(folder.get("driveId") or ""):
            if drive_id not in drives:
                drives[drive_id] = _name(await client.drive(drive_id) or {})
            name = f"{name} ({drives[drive_id]})" if drives[drive_id] else name
        sources.append(_source({**folder, "name": name}, "folder", str(folder["id"])))
    return SourcePage(sources, f"{_FOLDERS_STEP}{following}" if following else None)


def _name(entry: dict[str, Any]) -> str:
    return str(entry.get("name") or "").strip()


def _source(entry: dict[str, Any], kind: str, source_id: str) -> ExternalSource:
    url = f"https://drive.google.com/drive/folders/{source_id}"
    return ExternalSource(source_id, _name(entry) or source_id, kind, url=url)
