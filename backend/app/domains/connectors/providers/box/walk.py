"""Full pass: a depth-first walk of the chosen folders, one folder listing per page.

The cursor holds the whole walk, so a restart continues where it stopped. It stays small:
at most ``MAX_DEPTH`` open folders, each with the subfolders of one listing page.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.box.client import BoxNotFoundError
from app.domains.connectors.providers.box.config import is_box_id
from app.domains.connectors.providers.box.normalizer import wanted_file
from app.domains.connectors.providers.box.session import ITEM_FIELDS, Session, ancestors
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

MAX_DEPTH = 50
# Stops a listing whose markers go in a circle.
MAX_PAGES = 200_000
_FOLDER_FIELDS = "type,id,name,modified_at,etag,owned_by,item_status,path_collection"


async def _open_root(
    session: Session, state: dict[str, Any], folder_id: str
) -> NormalizedExternalItem:
    try:
        folder = await session.client.get(f"/folders/{folder_id}", {"fields": _FOLDER_FIELDS})
    except BoxNotFoundError as exc:
        # Ending without it would delete everything below, perhaps by mistake.
        raise ConnectorPermissionError("A chosen Box folder is missing or not readable") from exc
    if folder.get("item_status") not in (None, "active"):
        raise ConnectorPermissionError("A chosen Box folder is in the trash")
    state["chain"] = ancestors(folder)
    state["stack"] = [[folder_id, "", []]]
    return await session.item("folder", {**folder, "id": folder_id}, state["chain"])


def _prune(state: dict[str, Any]) -> None:
    """Drop finished folders, so an empty stack and no roots mean the walk is done."""
    stack = state["stack"]
    while stack and stack[-1][1] is None and not stack[-1][2]:
        stack.pop()


async def walk_step(
    session: Session, state: dict[str, Any], *, limit: int
) -> list[NormalizedExternalItem]:
    """List one folder page and advance ``state`` in place."""
    items: list[NormalizedExternalItem] = []
    state["pages"] = state.get("pages", 0) + 1
    if state["pages"] > MAX_PAGES:
        raise ConnectorProviderUnavailableError("Box folder listing does not end")
    stack: list[list[Any]] = state["stack"]
    if not stack:
        items.append(await _open_root(session, state, state["roots"].pop(0)))
        stack = state["stack"]
    frame = stack[-1]
    if frame[2]:
        if len(stack) >= MAX_DEPTH:
            raise ConnectorProviderUnavailableError("Box folders are nested too deeply")
        frame = [frame[2].pop(0), "", []]
        stack.append(frame)
    folder_id, marker = frame[0], frame[1]
    try:
        entries, frame[1] = await session.client.marker_page(
            f"/folders/{folder_id}/items", fields=ITEM_FIELDS, limit=limit, marker=marker
        )
    except BoxNotFoundError as exc:
        if len(stack) == 1:
            raise ConnectorPermissionError("A chosen Box folder disappeared") from exc
        stack.pop()  # Deleted while walking: what was in it is gone.
        _prune(state)
        return items
    chain = [*state["chain"], *(open_frame[0] for open_frame in stack)]
    for entry in entries:
        kind = entry.get("type")
        if kind == "file" and wanted_file(entry, session.config):
            items.append(await session.item("file", entry, chain))
        elif (
            kind == "folder"
            and is_box_id(entry.get("id"))
            # A chosen folder inside another one is walked once, as its own root.
            and entry["id"] not in session.config.folder_ids
        ):
            items.append(await session.item("folder", entry, chain))
            frame[2].append(entry["id"])
    _prune(state)
    return items
