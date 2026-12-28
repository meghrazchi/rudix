"""Reads chosen workspaces and whole sheets."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from app.domains.connectors.providers.smartsheet.access import sheet_access
from app.domains.connectors.providers.smartsheet.client import (
    SmartsheetClient,
    SmartsheetNoAccessError,
    SmartsheetNotFoundError,
    entries,
)
from app.domains.connectors.providers.smartsheet.config import MIME_TYPES, Settings
from app.domains.connectors.providers.smartsheet.normalizer import (
    Scope,
    Sheet,
    columns_of,
    comment_entries,
    file_item,
    group_item,
    group_rows,
    moment,
    sheet_item,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

ROWS_PER_PAGE = 1000
MAX_ROW_PAGES = 50
MAX_FOLDERS = 500
_GONE = (SmartsheetNotFoundError, SmartsheetNoAccessError)

# The items of one sheet, each with its text; files have none here.
Listed = list[tuple[NormalizedExternalItem, str | None]]


async def chosen_sheets(client: SmartsheetClient, settings: Settings) -> tuple[list[str], bool]:
    """The chosen sheets and every sheet of the chosen workspaces, folders included; and whether
    a workspace could be opened."""
    opened = False
    found = set(settings.sheet_ids)
    folders: list[str] = [f"/workspaces/{number}" for number in settings.workspace_ids]
    seen: set[str] = set()
    while folders:
        path = folders.pop()
        if path in seen:
            continue
        seen.add(path)
        if len(seen) > MAX_FOLDERS:
            raise ConnectorProviderUnavailableError(
                "The chosen workspaces hold too many folders. Choose single sheets."
            )
        try:
            children = await client.keyed(
                f"{path}/children", {"childrenResourceTypes": "sheets,folders"}
            )
        except _GONE:
            continue  # deleted or not shared any more: its sheets go with it
        opened = True
        for child in children:
            number = child.get("id")
            if not isinstance(number, int):
                raise ConnectorProviderUnavailableError("Smartsheet listed an entry without id.")
            if child.get("resourceType") == "folder":
                folders.append(f"/folders/{number}")
            elif child.get("resourceType") == "sheet":
                found.add(str(number))
    return sorted(found, key=int), opened


async def read_access(client: SmartsheetClient, sheet_id: str) -> ItemAccess:
    """The shares of the sheet and of its workspace; unknown when they cannot be read."""
    params: dict[str, str | int] = {"assetType": "sheet", "assetId": sheet_id}
    try:
        shares = await client.keyed("/shares", params, name="items")
        shares += await client.keyed(
            "/shares", {**params, "sharingInclude": "WORKSPACE"}, name="items"
        )
    except SmartsheetNoAccessError:
        return ItemAccess.unknown()
    return sheet_access(shares)


async def _rows(client: SmartsheetClient, sheet_id: str) -> tuple[dict[str, Any], list[Any]]:
    """The sheet and all of its rows."""
    rows: dict[int, dict[str, Any]] = {}
    for page in range(1, MAX_ROW_PAGES + 1):
        answer = await client.get(f"/sheets/{sheet_id}", {"page": page, "pageSize": ROWS_PER_PAGE})
        before = len(rows)
        for row in entries(answer, "rows"):
            if isinstance(row.get("id"), int):
                rows[row["id"]] = row
        total = answer.get("totalRowCount")
        if not isinstance(total, int):
            raise ConnectorProviderUnavailableError("Smartsheet did not say how many rows exist.")
        if len(rows) >= total:
            return answer, list(rows.values())
        if len(rows) == before:
            break
    raise ConnectorProviderUnavailableError("Smartsheet did not send all rows of a sheet.")


def _url(client: SmartsheetClient, value: Any) -> str:
    home = f"app.smartsheet.{client.region}"
    address = value if isinstance(value, str) else ""
    parts = urlsplit(address)
    if parts.scheme == "https" and parts.netloc == home:
        return address
    return f"https://{home}/"


def file_type(name: str) -> str | None:
    return MIME_TYPES.get(name.rpartition(".")[2].lower()) if "." in name else None


def is_usable(attachment: Mapping[str, Any], settings: Settings) -> bool:
    """A file of a supported type that is not too large."""
    size = attachment.get("sizeInKb")
    return (
        attachment.get("attachmentType") == "FILE"
        and isinstance(attachment.get("id"), int)
        and file_type(str(attachment.get("name") or "")) is not None
        and not (isinstance(size, int) and size * 1024 > settings.max_bytes)
    )


async def read_sheet(
    client: SmartsheetClient, settings: Settings, scope: Scope, sheet_id: str
) -> Listed | None:
    """Every item of one sheet; None when the sheet is gone or closed to this account."""
    try:
        answer, rows = await _rows(client, sheet_id)
    except _GONE:
        return None
    path = f"/sheets/{sheet_id}"
    discussions: list[dict[str, Any]] = []
    attachments: list[dict[str, Any]] = []
    try:
        if settings.include_discussions:
            discussions = await client.numbered(f"{path}/discussions", {"include": "comments"})
        if settings.include_attachments:
            attachments = await client.numbered(f"{path}/attachments")
        access = await read_access(client, sheet_id)
    except SmartsheetNotFoundError:
        return None  # deleted while it was read
    columns, primary = columns_of(answer.get("columns"))
    sheet = Sheet(
        id=sheet_id,
        name=str(answer.get("name") or f"Sheet {sheet_id}"),
        url=_url(client, answer.get("permalink")),
        modified_at=moment(answer.get("modifiedAt")),
        access=access,
        columns=columns,
        primary=primary,
    )
    on_rows: dict[Any, list[dict[str, Any]]] = {}
    on_sheet = []
    for discussion in discussions:
        if discussion.get("parentType") == "ROW":
            on_rows.setdefault(discussion.get("parentId"), []).append(discussion)
        else:
            on_sheet.append(discussion)
    comments = {row: comment_entries(found) for row, found in on_rows.items()}
    listed: Listed = [sheet_item(scope, sheet, comment_entries(on_sheet))]
    listed += [group_item(scope, sheet, group) for group in group_rows(sheet, rows, comments)]
    files: dict[int, NormalizedExternalItem] = {}
    for attachment in attachments:
        if is_usable(attachment, settings):
            name = str(attachment["name"])
            mime = str(file_type(name))
            files[attachment["id"]] = file_item(scope, sheet, attachment, name, mime)
    return listed + [(item, None) for item in files.values()]
