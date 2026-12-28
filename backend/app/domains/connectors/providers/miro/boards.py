"""Reading one board: its sharing, its items, and an uploaded file."""

from __future__ import annotations

import re
from typing import Any

from app.domains.connectors.providers.miro.client import (
    MiroClient,
    MiroNotFoundError,
    MiroRefusedError,
    rows,
)
from app.domains.connectors.providers.miro.config import MiroConfig, is_number
from app.domains.connectors.providers.miro.normalizer import file_title
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

PAGE_LIMIT = 50
# 7,500 items; one call of the engine must end in time.
MAX_ITEM_PAGES = 150
_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
}
_EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,5})$")


async def open_board(
    client: MiroClient, config: MiroConfig, board_id: str
) -> dict[str, Any] | None:
    """None when the board is gone, hidden from this account, or in another team."""
    try:
        board = await client.get(f"/v2/boards/{board_id}")
    except (MiroNotFoundError, ConnectorPermissionError):
        return None
    team = board.get("team")
    if board.get("id") != board_id or not isinstance(team, dict) or not team.get("id"):
        raise ConnectorProviderUnavailableError("The answer of Miro does not describe the board.")
    return board if str(team["id"]) == config.team_id else None


async def read_items(client: MiroClient, board_id: str) -> tuple[list[dict[str, Any]], bool]:
    """All items of a board, and whether there are more than can be read."""
    found: dict[str, dict[str, Any]] = {}
    cursors: set[str] = set()
    cursor = ""
    for _ in range(MAX_ITEM_PAGES):
        params: dict[str, str | int] = {"limit": PAGE_LIMIT}
        if cursor:
            params["cursor"] = cursor
        page = await client.get(f"/v2/boards/{board_id}/items", params)
        for row in rows(page):
            if not is_number(row.get("id")):
                raise ConnectorProviderUnavailableError("Miro sent an item without id.")
            found[row["id"]] = row
        cursor = str(page.get("cursor") or "")
        if not cursor:
            return list(found.values()), False
        if cursor in cursors:
            raise ConnectorProviderUnavailableError("Miro repeats a page of a board.")
        cursors.add(cursor)
    return list(found.values()), True


def _extension(title: str) -> str:
    match = _EXTENSION.search(title)
    return match.group(1).lower() if match else ""


def is_readable_file(item: dict[str, Any]) -> bool:
    """Uploaded documents of a kind Rudix reads; a title without extension is tried."""
    return item.get("type") == "document" and _extension(file_title(item)) in ("", *_TYPES)


async def is_gone(client: MiroClient, config: MiroConfig, item_id: str) -> bool:
    """Whether a stored item was deleted, closed, or is not chosen any more. An answer that
    cannot be used is no proof."""
    kind, _, rest = item_id.partition(":")
    board_id, _, number = rest.partition(":")
    if board_id not in config.boards or (kind == "file" and not config.include_documents):
        return True
    try:
        if await open_board(client, config, board_id) is None:
            return True
        if kind == "board":
            return False
        found = await client.get(f"/v2/boards/{board_id}/documents/{number}")
    except (MiroNotFoundError, ConnectorPermissionError):
        return True
    except MiroRefusedError:
        return False
    return not is_readable_file({"type": "document", **found})


async def read_file(
    client: MiroClient, config: MiroConfig, board_id: str, item_id: str
) -> tuple[bytes, str, str] | None:
    board_path = f"/v2/boards/{board_id}"
    item = await client.get(f"{board_path}/documents/{item_id}")
    data = item.get("data")
    address = str(data.get("documentUrl") or "") if isinstance(data, dict) else ""
    if not address:
        raise ConnectorContentError("Miro names no address for a file.")
    content = await client.download(await client.resource(address, board_path), config.max_bytes)
    title = file_title(item)
    kind = _extension(title)
    if not kind and content.startswith(b"%PDF-"):
        kind = "pdf"
        title = f"{title}.pdf"
    if kind not in _TYPES:
        return None
    name = "".join(c if c.isalnum() or c in " -_." else "_" for c in title)[-100:]
    return content, name, _TYPES[kind]
