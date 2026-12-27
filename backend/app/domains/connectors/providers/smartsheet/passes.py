"""Full pass and changes: one sheet after the other.

Smartsheet has no change feed that covers rows, comments, files, and shares, so both read every
chosen sheet; unchanged items cost no download and no embedding. The cursor holds the sheets
still to read and, per sheet, the ids of its items (no text, no people), so that the next run
can name what is gone. It survives a restart.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from app.domains.connectors.providers.smartsheet.reader import Listed
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.services.provider_adapter import DeltaItem, DeltaPage, ItemPage

# Beyond this a delta cannot name deletions and asks for a full pass.
MAX_KNOWN = 50_000
_KINDS = {"r": "rows", "f": "file"}

State = dict[str, Any]
Chosen = Callable[[], Awaitable[list[str]]]
Read = Callable[[str], Awaitable[Listed | None]]


def _short(item_id: str) -> str:
    kind, _, rest = item_id.partition(":")
    return f"{kind[0]}{rest.partition(':')[2]}"


def _ids(sheet_id: str, known: list[str]) -> list[str]:
    return [f"sheet:{sheet_id}"] + [f"{_KINDS[k[0]]}:{sheet_id}:{k[1:]}" for k in known]


def _remember(state: State, sheet_id: str, listed: Listed) -> None:
    ids = [_short(item.provider_item_id) for item, _ in listed[1:]]
    held = sum(len(known) + 1 for known in state["known"].values())
    if held + len(ids) + 1 > MAX_KNOWN:
        state["partial"] = True
    else:
        state["known"][sheet_id] = ids


async def full_page(cursor: State, chosen: Chosen, read: Read) -> ItemPage:
    if "todo" not in cursor:
        state: State = {"phase": "full", "todo": await chosen(), "known": {}}
        return ItemPage(items=[], next_cursor=state, has_more=True)
    if not cursor["todo"]:
        return ItemPage(items=[])
    sheet_id, rest = cursor["todo"][0], cursor["todo"][1:]
    state = {**cursor, "todo": rest, "known": dict(cursor["known"])}
    listed = await read(sheet_id)
    if listed is not None:
        _remember(state, sheet_id, listed)
    return ItemPage(items=[item for item, _ in listed or []], next_cursor=state, has_more=True)


async def delta_page(cursor: State, chosen: Chosen, read: Read) -> DeltaPage:
    if cursor.get("phase") != "delta":
        if "known" not in cursor or cursor.get("partial"):
            return DeltaPage(full_pass_needed=True)
        todo = await chosen()
        old = dict(cursor["known"])
        total = sum(len(known) + 1 for known in old.values())
        state: State = {"phase": "delta", "todo": todo, "old": old, "known": {}, "total": total}
        # Sheets that are not chosen or not in a chosen workspace any more.
        gone = [i for sheet in sorted(set(old) - set(todo)) for i in _ids(sheet, old.pop(sheet))]
        return _page(state, [], gone, missing=0)
    sheet_id, rest = cursor["todo"][0], cursor["todo"][1:]
    old = dict(cursor["old"])
    state = {**cursor, "todo": rest, "old": old, "known": dict(cursor["known"])}
    listed = await read(sheet_id)
    before = _ids(sheet_id, old[sheet_id]) if sheet_id in old else []
    old.pop(sheet_id, None)
    if listed is not None:
        _remember(state, sheet_id, listed)
    now = {item.provider_item_id for item, _ in listed or []}
    items = [DeltaItem(item.provider_item_id, item=item) for item, _ in listed or []]
    gone = [item_id for item_id in before if item_id not in now]
    return _page(state, items, gone, missing=cursor["missing"])


def _page(state: State, items: list[DeltaItem], gone: list[str], *, missing: int) -> DeltaPage:
    missing += len(gone)
    if is_too_much_missing(missing, state["total"]):
        return DeltaPage(full_pass_needed=True)
    items += [DeltaItem(item_id, is_deleted=True) for item_id in gone]
    if not state["todo"] and not state["old"]:
        done: State = {"phase": "done", "known": state["known"]}
        if state.get("partial"):
            done["partial"] = True
        return DeltaPage(items=items, next_cursor=done, full_pass_needed=bool(state.get("partial")))
    return DeltaPage(items=items, next_cursor={**state, "missing": missing}, has_more=True)
