"""The full pass and the changes, one list page per call.

Full-pass cursor: {phase: "full", org, facts, started, stage, at, waits, refused}
Delta cursor:     {phase: "delta", org, facts, since} between runs; during a run also
                  {started, stage, at, waits, removed, again}

``org`` is the Zoho organization and ``facts`` the fingerprint of its rights and fields. When
one of them changes, records nobody touched may read differently, so a full pass follows.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.zoho_crm.client import ZohoRequestError
from app.domains.connectors.providers.zoho_crm.facts import has_more, rows_of
from app.domains.connectors.providers.zoho_crm.normalizer import (
    EPOCH,
    MODULES,
    is_live,
    parse_time,
    record_id,
    stamp,
)
from app.domains.connectors.providers.zoho_crm.reader import (
    MAX_ROWS,
    NoteIndex,
    Reader,
    Row,
    next_token,
    note_parent,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

OVERLAP = timedelta(minutes=10)
# More removals than this in one run are checked by a full pass instead of being believed.
MAX_DELTA_REMOVALS = 200
MAX_DELETED_PAGES = 10
# How many calls may end with an unfinished note index before it is given up.
MAX_WAITS = 60

_NAMES = tuple(MODULES)
_DELTA = (
    *((name, "deleted") for name in _NAMES),
    ("Leads", "converted"),
    *((name, "changed") for name in _NAMES),
    ("Notes", "notes"),
)
# Finds or starts the note index of this run.
FindIndex = Callable[[str], NoteIndex]


def _now() -> str:
    return stamp(datetime.now(UTC))


async def _index_ready(reader: Reader, state: Mapping[str, Any], find: FindIndex) -> bool:
    """Whether the texts can be built now; False asks for another call first."""
    if not reader.facts.noted or int(state.get("waits") or 0) >= MAX_WAITS:
        return True
    index = find(str(state["started"]))
    await reader.advance(index)
    reader.index = index
    return index.done


async def _until_late(
    reader: Reader,
    rows: list[Row],
    at: Mapping[str, Any],
    following: dict[str, Any] | None,
    build: Callable[[Row], Awaitable[None]],
) -> dict[str, Any] | None:
    """Builds the rows; when time is up, the next page is this list again, behind the last
    record that was built."""
    last = at.get("after")
    seen = [position for position, row in enumerate(rows) if last and row.get("id") == last]
    todo = rows[seen[0] + 1 :] if seen else rows
    for position, row in enumerate(todo):
        if position and reader.out_of_time:
            return {**at, "after": todo[position - 1].get("id")}
        await build(row)
    return following


async def full_page(
    reader: Reader, cursor: Mapping[str, Any], page_size: int, find: FindIndex
) -> ItemPage:
    facts = reader.facts
    if cursor.get("phase") == "full" and cursor.get("org") != facts.org:
        # Going on would keep what the other organization listed among the items of this pass.
        raise ConnectorPermissionError(
            "The Zoho CRM organization changed during the sync. Start the sync again."
        )
    if cursor.get("phase") != "full":
        # An empty first page: the stored cursor after a full pass is never empty.
        first = {"phase": "full", "org": facts.org, "facts": facts.fingerprint}
        return ItemPage(
            items=[],
            next_cursor={
                **first,
                "started": _now(),
                "stage": 0,
                "at": None,
                "waits": 0,
                "refused": [],
            },
            has_more=True,
        )
    if not await _index_ready(reader, cursor, find):
        waits = int(cursor["waits"]) + 1
        return ItemPage(items=[], next_cursor={**cursor, "waits": waits}, has_more=True)
    position = int(cursor["stage"])
    stage = _next_module(reader, position)
    if stage is None:
        return ItemPage(items=[])
    at = (cursor["at"] if stage == position else None) or {"since": stamp(EPOCH)}
    name = _NAMES[stage]
    items: list[NormalizedExternalItem] = []

    async def build(row: Row) -> None:
        if is_live(row) and (item := await reader.item(name, row)):
            items.append(item)

    refused = list(cursor["refused"])
    following: dict[str, Any] | None = None
    try:
        rows, following = await reader.changed(name, at, page_size)
        following = await _until_late(reader, rows, at, following, build)
    except (ZohoRequestError, ConnectorPermissionError):
        # Go on with the others; ``find_gone`` keeps what cannot be asked for.
        refused.append(name)
        if set(refused) >= set(facts.columns):
            raise
    if following is None:
        upcoming = _next_module(reader, stage + 1)
        if upcoming is None:
            return ItemPage(items=items)
        stage = upcoming
    return ItemPage(
        items=items,
        next_cursor={**cursor, "stage": stage, "at": following, "refused": refused},
        has_more=True,
    )


def _next_module(reader: Reader, position: int) -> int | None:
    names = reader.facts.columns
    return next((i for i in range(position, len(_NAMES)) if _NAMES[i] in names), None)


def _next_change(reader: Reader, position: int) -> int | None:
    facts = reader.facts
    for stage in range(position, len(_DELTA)):
        name, _ = _DELTA[stage]
        if name in facts.columns or (name == "Notes" and facts.noted):
            return stage
    return None


async def delta_page(
    reader: Reader, cursor: Mapping[str, Any], page_size: int, find: FindIndex
) -> DeltaPage:
    facts = reader.facts
    since = cursor.get("started") if cursor.get("phase") == "full" else cursor.get("since")
    if not since or cursor.get("org") != facts.org:
        return DeltaPage(full_pass_needed=True)
    state = dict(cursor)
    if state["phase"] == "full" or "stage" not in state:
        state = {
            "phase": "delta",
            "org": facts.org,
            "facts": state.get("facts"),
            "since": since,
            "started": _now(),
            "stage": 0,
            "at": None,
            "waits": 0,
            "removed": 0,
            "again": state.get("facts") != facts.fingerprint,
        }
    changes: list[DeltaItem] = []
    stage = _next_change(reader, int(state["stage"]))
    following: dict[str, Any] | None = None
    if stage is not None:
        name, what = _DELTA[stage]
        at = state["at"] if stage == int(state["stage"]) else None
        # The first page of a list costs one credit per record with notes. When more pages
        # follow, the index is cheaper.
        if at and what in ("changed", "notes") and not await _index_ready(reader, state, find):
            state["waits"] += 1
            return DeltaPage(next_cursor=state, has_more=True)
        at = at or {"since": stamp(parse_time(since) - OVERLAP)}
        try:
            following = await _STAGES[what](reader, name, at, page_size, changes)
        except (ZohoRequestError, ConnectorPermissionError):
            state["again"] = True  # one list is refused; the full pass finds what it had
        if at.get("page", 1) >= MAX_DELETED_PAGES and following:
            state["again"], following = True, None
    removed = sum(change.is_deleted for change in changes)
    state["removed"] += removed
    if state["removed"] > MAX_DELTA_REMOVALS:
        state["again"] = True
        changes = [change for change in changes if not change.is_deleted]
    if stage is not None and following is None:
        stage = _next_change(reader, stage + 1)
    if stage is None:
        done = {
            "phase": "delta",
            "org": facts.org,
            "facts": facts.fingerprint,
            "since": state["started"],
        }
        # Also when rights changed since the first page of these changes.
        again = state["again"] or state["facts"] != facts.fingerprint
        return DeltaPage(items=changes, next_cursor=done, full_pass_needed=again)
    return DeltaPage(
        items=changes, next_cursor={**state, "stage": stage, "at": following}, has_more=True
    )


async def _deleted(
    reader: Reader, name: str, at: Mapping[str, Any], limit: int, changes: list[DeltaItem]
) -> dict[str, Any] | None:
    page, since = int(at.get("page") or 1), str(at["since"])
    params: dict[str, str | int] = {"type": "all", "page": page, "per_page": MAX_ROWS}
    answer = await reader.client.get(f"/{name}/deleted", params, since=since)
    for row in rows_of(answer, "data"):
        when = row.get("deleted_time")
        key = record_id(row.get("id"))
        if key and (when is None or parse_time(when) >= parse_time(since)):
            changes.append(_gone(name, key))
    return {"since": since, "page": page + 1} if has_more(answer) else None


async def _converted(
    reader: Reader, name: str, at: Mapping[str, Any], limit: int, changes: list[DeltaItem]
) -> dict[str, Any] | None:
    """A converted lead lives on as an account, a contact, and a deal."""
    rows, following = await reader.changed(name, at, MAX_ROWS, converted=True)
    changes += [_gone(name, key) for row in rows if (key := record_id(row.get("id")))]
    return following


async def _changed(
    reader: Reader, name: str, at: Mapping[str, Any], limit: int, changes: list[DeltaItem]
) -> dict[str, Any] | None:
    async def build(row: Row) -> None:
        await _add(reader, name, row, changes)

    rows, following = await reader.changed(name, at, limit)
    return await _until_late(reader, rows, at, following, build)


async def _notes(
    reader: Reader, name: str, at: Mapping[str, Any], limit: int, changes: list[DeltaItem]
) -> dict[str, Any] | None:
    """Records with new or edited notes: a note does not have to change its record."""
    since = str(at["since"])
    params: dict[str, str | int] = {"fields": "Parent_Id,Modified_Time", "per_page": MAX_ROWS}
    if at.get("token"):
        params["page_token"] = str(at["token"])
    answer = await reader.client.get("/Notes", params, since=since)
    parents: dict[str, str | None] = {}
    for note in rows_of(answer, "data"):
        module, key = note_parent(note)
        if key and parse_time(note.get("Modified_Time")) >= parse_time(since):
            parents[key] = module
    following: dict[str, Any] | None = None
    if has_more(answer):
        following = {"since": since, "token": next_token(answer, at.get("token"))}
    rows: list[Row] = []
    places: dict[str, str] = {}
    for module in _NAMES:
        keys = [key for key, where in parents.items() if where in (None, module)]
        if keys and module in reader.facts.noted:
            found = await reader.by_ids(module, keys)
            rows += found.values()
            places |= dict.fromkeys(found, module)

    async def build(row: Row) -> None:
        await _add(reader, places[row["id"]], row, changes)

    return await _until_late(reader, rows, at, following, build)


_STAGES = {"deleted": _deleted, "converted": _converted, "changed": _changed, "notes": _notes}


def _gone(module: str, key: str) -> DeltaItem:
    return DeltaItem(provider_item_id=f"{MODULES[module].kind}:{key}", is_deleted=True)


async def _add(reader: Reader, module: str, row: Row, changes: list[DeltaItem]) -> None:
    if not is_live(row):
        if key := record_id(row.get("id")):
            changes.append(_gone(module, key))
    elif item := await reader.item(module, row):
        changes.append(DeltaItem(provider_item_id=item.provider_item_id, item=item))
