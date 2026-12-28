"""Changes since the last run.

One scan per board names the items to read again: by "last updated", by comments and replies
(which do not touch that time), and by the activity log, the only place that shows removals. When
a scan cannot name everything, the board is listed again, or a full pass is asked for.
"""

from __future__ import annotations

import copy
import re
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.monday.client import MondayTooHeavyError
from app.domains.connectors.providers.monday.config import ID_PATTERN
from app.domains.connectors.providers.monday.full_pass import (
    DOCS_PER_PAGE,
    State,
    finished,
    next_items,
    now,
    remember,
    take,
)
from app.domains.connectors.providers.monday.normalizer import (
    number,
    optional_rows,
    rows,
    timestamp,
)
from app.domains.connectors.providers.monday.queries import (
    CHANGES,
    OLDER_UPDATES,
    SCAN_LOGS,
    SCAN_ROWS,
)
from app.domains.connectors.providers.monday.reader import (
    RETIRED,
    Reader,
    doc_signature,
    read_items,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.services.provider_adapter import DeltaItem, DeltaPage

ITEMS_PER_READ = 25
# Clocks differ and lists lag behind; repeats have the same hash and cost little.
OVERLAP = timedelta(minutes=15)
# Shorter for the log: a deleted group leads to a full pass, again as long as it is in sight.
LOG_OVERLAP = timedelta(minutes=5)
# The lowest plan keeps the activity log for a week.
LONGEST_BREAK = timedelta(days=6)
OLDER_PAGES = 5
_REMOVALS = frozenset(
    "archive_pulse batch_delete_pulses delete_pulse move_pulse_from_board".split()
    + "archive_group_pulse delete_group_pulse".split()
)
_GROUP_REMOVALS = frozenset({"archive_group", "delete_group"})


async def delta_page(reader: Reader, cursor: dict[str, Any], page_size: int) -> DeltaPage:
    state: State = copy.deepcopy(cursor)
    if state.get("phase") != "delta":
        started = timestamp(state.get("started_at"))
        if state.get("phase") != "done" or now() - started > LONGEST_BREAK:
            return DeltaPage(next_cursor=cursor, full_pass_needed=True)
        chosen = await reader.chosen()
        if set(chosen.boards) != set(state["sigs"]):
            return DeltaPage(next_cursor=cursor, full_pass_needed=True)
        state = {
            **state,
            "phase": "delta",
            "before": state["started_at"],
            "started_at": now().isoformat(),
            "scan": chosen.boards,
            "ids": [],
            "boards": [],
            # Docs have no list of changes; every known one is compared.
            "docs": sorted({*chosen.docs, *state["doc_sigs"]}, key=int),
        }
    items: list[DeltaItem] = []
    if state["scan"]:
        if not await _scan(reader, state, state["scan"][0]):
            # Nothing was written from this run, so the next one starts at the same place.
            back = finished({**state, "started_at": state["before"]})
            return DeltaPage(next_cursor=back, full_pass_needed=True)
        state["scan"] = state["scan"][1:]
    elif state["ids"]:
        items = await _changed_items(reader, state, page_size)
    elif state["boards"]:
        records, gone = await next_items(reader, state, page_size)
        items = _upserts(records) + _deletes(gone)
    elif state["docs"]:
        items = await _changed_docs(reader, state, page_size)
        if not state["docs"]:
            missing = state.pop("missing_docs", [])
            if is_too_much_missing(len(missing), len(state["doc_sigs"])):
                return DeltaPage(items=items, full_pass_needed=True)
            for object_id in missing:
                del state["doc_sigs"][object_id]
            items += _deletes([f"doc:{object_id}" for object_id in missing])
    else:
        return DeltaPage(next_cursor=finished(state))
    return DeltaPage(items=items, next_cursor=state, has_more=True)


def _upserts(records: list[NormalizedExternalItem]) -> list[DeltaItem]:
    return [DeltaItem(record.provider_item_id, item=record) for record in records]


def _deletes(ids: list[str]) -> list[DeltaItem]:
    return [DeltaItem(item_id, is_deleted=True) for item_id in ids]


async def _scan(reader: Reader, state: State, board_id: str) -> bool:
    """Note what to read again of one board; False when only a full pass can tell."""
    before = timestamp(state["before"])
    since = before - OVERLAP
    times = {"from": _iso(before - LOG_OVERLAP), "since": _iso(since)}
    try:
        data = await reader.client.ask(CHANGES, ids=[board_id], **times)
    except MondayTooHeavyError:
        return False
    board = reader.only_board(data)
    info = reader.learn(board, data.get("me"))
    removed = _logged(rows(board, "activity_logs"))
    if not info.active or removed is None:
        return False
    listing = board.get("items_page")
    recent = _since(rows(listing if isinstance(listing, dict) else {}, "items"), since)
    ids = {number(item.get("id")) for item in recent} | removed.ids
    again = info.signature != state["sigs"][board_id] or removed.group_restored
    again = again or len(recent) == SCAN_ROWS
    if reader.settings.include_updates and not again:
        spoken = await _commented(reader, board_id, board, rows(data, "replies"), since)
        again = spoken is None
        ids |= spoken or set()
    if again:
        state["boards"].append(board_id)
    state["ids"] = sorted({*state["ids"], *ids}, key=int)
    return True


def _iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _since(entries: list[dict[str, Any]], since: datetime) -> list[dict[str, Any]]:
    return [
        entry
        for entry in entries
        if max(timestamp(entry.get("created_at")), timestamp(entry.get("updated_at"))) >= since
    ]


class _Logged:
    def __init__(self) -> None:
        self.ids: set[str] = set()
        self.group_restored = False


def _logged(logs: list[dict[str, Any]]) -> _Logged | None:
    """The items the activity log names; None when it does not name everything that went."""
    if len(logs) >= SCAN_LOGS:
        return None
    found = _Logged()
    for log in logs:
        event = log.get("event")
        try:
            details = read_json(str(log.get("data")))
        except ValueError:
            details = None
        ids = _pulses(details if isinstance(details, dict) else {})
        if event in _GROUP_REMOVALS or (event in _REMOVALS and not ids):
            return None
        found.ids |= ids
        found.group_restored = found.group_restored or event == "restore_group"
    return found


def _pulses(details: dict[str, Any]) -> set[str]:
    several = details.get("pulse_ids")
    values = [details.get("pulse_id"), *(several if isinstance(several, list) else [])]
    return {str(value) for value in values if re.fullmatch(ID_PATTERN, str(value))}


async def _commented(
    reader: Reader,
    board_id: str,
    board: dict[str, Any],
    replies: list[dict[str, Any]],
    since: datetime,
) -> set[str] | None:
    """Items with new comments or replies; None when there are too many to name them."""
    updates = rows(board, "updates")
    recent = _since(updates, since)
    if len(recent) == SCAN_ROWS or len(replies) == SCAN_ROWS:
        return None
    ids = {number(update["item_id"]) for update in recent if update.get("item_id")}
    open_replies = {number(reply.get("id")) for reply in replies}
    page = 1
    while True:
        for update in updates:
            answers = {str(reply.get("id")) for reply in optional_rows(update, "replies")}
            if answers & open_replies and update.get("item_id"):
                ids.add(number(update["item_id"]))
            open_replies -= answers
        if not open_replies or len(updates) < SCAN_ROWS:
            # A reply without an update belongs to one that is gone by now.
            return ids
        page += 1
        if page > OLDER_PAGES + 1:
            return None
        data = await reader.client.ask(OLDER_UPDATES, ids=[board_id], page=page)
        updates = rows(reader.only_board(data), "updates")


async def _changed_items(reader: Reader, state: State, page_size: int) -> list[DeltaItem]:
    size = min(ITEMS_PER_READ, page_size)
    while True:
        batch = state["ids"][:size]
        try:
            found = await read_items(reader.client, reader.settings, batch)
            break
        except MondayTooHeavyError:
            if size == 1:
                raise
            size //= 2
    take(state, "ids", len(batch))
    result: list[DeltaItem] = []
    for item_id in batch:
        item = found.get(item_id)
        board = item.get("board") if item else None
        board_id = number(board.get("id")) if isinstance(board, dict) else ""
        parent = item.get("parent_item") if item else None
        if isinstance(parent, dict):
            # The text of a subitem is part of its item.
            state["ids"] = sorted({*state["ids"], number(parent.get("id"))}, key=int)
        if item is None or parent or item.get("state") in RETIRED or board_id not in state["sigs"]:
            result += _deletes([f"item:{item_id}", *state["files"].pop(item_id, [])])
            continue
        listed = await reader.records([item], (await reader.board(board_id)).access)
        gone = remember(reader, state, listed)
        result += _upserts(listed.records) + _deletes(gone)
    return result


async def _changed_docs(reader: Reader, state: State, page_size: int) -> list[DeltaItem]:
    batch = take(state, "docs", min(DOCS_PER_PAGE, page_size))
    found = await reader.docs(batch)
    result = []
    for object_id in batch:
        record = found.get(object_id)
        if record is None:
            if object_id in state["doc_sigs"]:
                state.setdefault("missing_docs", []).append(object_id)
        elif state["doc_sigs"].get(object_id) != doc_signature(record):
            state["doc_sigs"][object_id] = doc_signature(record)
            result += _upserts([record])
    return result
