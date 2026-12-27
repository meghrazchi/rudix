"""The full pass: the chosen boards one after the other, then the docs found on them.

The cursor of the sync engine holds everything needed to go on after a restart:

- ``boards`` and ``docs``: what is still to read, ``cursor``: the page of the first board;
- ``sigs``, ``files``, ``doc_sigs``: what the delta compares with later. No text, no people.

A page cursor of monday.com works for 60 minutes. After a longer break the board starts again;
items that did not change cost nothing the second time.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.providers.monday.client import MondayRefusedError, MondayTooHeavyError
from app.domains.connectors.providers.monday.reader import Found, Reader, doc_signature
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderUnavailableError,
    ItemPage,
)

State = dict[str, Any]

ITEMS_PER_PAGE = 50
DOCS_PER_PAGE = 25
MAX_RESTARTS = 20
# Items whose files are remembered, so that a delta notices a removed file.
MAX_ITEMS_WITH_FILES = 20_000


def now() -> datetime:
    return datetime.now(UTC)


async def full_page(reader: Reader, cursor: dict[str, Any], page_size: int) -> ItemPage:
    if cursor.get("phase") == "done":
        return ItemPage(items=[])
    state: State = copy.deepcopy(cursor)
    if "phase" not in state:
        chosen = await reader.chosen()
        state = {
            "phase": "full",
            "started_at": now().isoformat(),
            "boards": chosen.boards,
            "docs": chosen.docs,
            "sigs": {},
            "files": {},
            "doc_sigs": {},
        }
    items: list[NormalizedExternalItem] = []
    if state["boards"]:
        items, _ = await next_items(reader, state, page_size)
    elif state["docs"]:
        batch = take(state, "docs", min(DOCS_PER_PAGE, page_size))
        for object_id, record in (await reader.docs(batch)).items():
            state["doc_sigs"][object_id] = doc_signature(record)
            items.append(record)
    else:
        state = finished(state)
    return ItemPage(items=items, next_cursor=state, has_more=True)


def finished(state: State) -> State:
    return {
        "phase": "done",
        **{name: state[name] for name in ("started_at", "sigs", "files", "doc_sigs")},
    }


def take(state: State, name: str, count: int) -> list[str]:
    batch: list[str] = state[name][:count]
    state[name] = state[name][count:]
    return batch


async def next_items(
    reader: Reader, state: State, page_size: int
) -> tuple[list[NormalizedExternalItem], list[str]]:
    """The next page of the first board of the list, and the ids of files no longer there."""
    board_id = state["boards"][0]
    while True:
        cursor = state.get("cursor")
        limit = min(state.get("limit", ITEMS_PER_PAGE), page_size)
        try:
            info, raw, following = await reader.page(board_id, cursor, limit)
            break
        except MondayTooHeavyError:
            if limit == 1:
                raise
            state["limit"] = limit // 2
        except MondayRefusedError as exc:
            if cursor is None:
                raise
            state["restarts"] = state.get("restarts", 0) + 1
            if state["restarts"] > MAX_RESTARTS:
                raise ConnectorProviderUnavailableError(
                    "monday.com does not let Rudix read a board to its end."
                ) from exc
            del state["cursor"]
    if cursor is None:
        state["sigs"][board_id] = info.signature
    found = await reader.records(raw, info.access)
    gone = remember(reader, state, found)
    if following:
        state["cursor"] = following
    else:
        state["boards"] = state["boards"][1:]
        for name in ("cursor", "limit", "restarts"):
            state.pop(name, None)
    return found.records, gone


def remember(reader: Reader, state: State, found: Found) -> list[str]:
    """Note the docs and files of items; the ids of files an item had before and has no more."""
    if reader.settings.include_docs:
        state["docs"] = sorted({*state["docs"], *found.docs}, key=int)
    files = state["files"]
    gone = []
    for record in found.records:
        item_id = record.provider_item_id
        if not item_id.startswith("item:"):
            continue
        present = found.files.get(item_id[5:], [])
        gone += sorted(set(files.pop(item_id[5:], [])) - set(present))
        if present and len(files) < MAX_ITEMS_WITH_FILES:
            files[item_id[5:]] = present
    return gone
