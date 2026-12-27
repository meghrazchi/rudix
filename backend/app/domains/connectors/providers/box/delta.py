"""Delta pass: the user's ``changes`` event stream.

An event only says that something happened. For a file the current state is read, which
covers edits, moves in and out, trash, restore, and duplicate events alike. A folder or
collaboration change can affect many items, so it asks for a full pass instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.box.client import BoxClient, BoxNotFoundError
from app.domains.connectors.providers.box.config import is_box_id
from app.domains.connectors.providers.box.normalizer import provider_item_id, wanted_file
from app.domains.connectors.providers.box.session import ITEM_FIELDS, Session, ancestors
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    DeltaItem,
)

# Changes to a folder that move, hide, or add many items at once.
_FOLDER_EVENTS = frozenset(
    {"ITEM_MOVE", "ITEM_TRASH", "ITEM_UNDELETE_VIA_TRASH", "ITEM_COPY", "ITEM_RENAME"}
)
_ACCESS_EVENT_PREFIXES = ("COLLAB_", "COLLABORATION_")


@dataclass
class Changes:
    file_ids: list[str]
    needs_full_pass: bool


async def stream_position(client: BoxClient, position: str) -> tuple[list[Any], str]:
    """Read one chunk of the stream; ``now`` returns only the latest position."""
    data = await client.get(
        "/events", {"stream_type": "changes", "stream_position": position, "limit": 100}
    )
    entries = data.get("entries")
    raw = data.get("next_stream_position")
    following = "" if raw is None else str(raw)
    if not isinstance(entries, list) or not following:
        raise ConnectorProviderUnavailableError("Box event answer is incomplete")
    return entries, following


def classify(events: list[Any]) -> Changes:
    file_ids: dict[str, None] = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        name = str(event.get("event_type") or "")
        if name.startswith(_ACCESS_EVENT_PREFIXES):
            return Changes([], needs_full_pass=True)
        source = event.get("source")
        source = source if isinstance(source, dict) else {}
        kind = source.get("type") or source.get("item_type")
        box_id = str(source.get("id") or source.get("item_id") or "")
        if kind == "file" and is_box_id(box_id):
            file_ids[box_id] = None
        elif name in _FOLDER_EVENTS and kind != "web_link":
            # A folder, or an event that does not say what it was about.
            return Changes([], needs_full_pass=True)
    return Changes(list(file_ids), needs_full_pass=False)


async def file_change(session: Session, file_id: str) -> DeltaItem:
    """What the current state of one file means for the chosen folders."""
    item_id = provider_item_id("file", file_id)
    try:
        entry = await session.client.get(
            f"/files/{file_id}", {"fields": f"{ITEM_FIELDS},path_collection"}
        )
    except BoxNotFoundError:
        return DeltaItem(provider_item_id=item_id, is_deleted=True)
    except ConnectorPermissionError:
        return DeltaItem(provider_item_id=item_id, permission_revoked=True)
    if entry.get("item_status") not in (None, "active"):
        return DeltaItem(provider_item_id=item_id, is_deleted=True)
    chain = ancestors(entry)
    entry = {**entry, "id": file_id}
    if not set(chain).intersection(session.config.folder_ids) or not wanted_file(
        entry, session.config
    ):
        return DeltaItem(provider_item_id=item_id, is_deleted=True)
    return DeltaItem(provider_item_id=item_id, item=await session.item("file", entry, chain))
