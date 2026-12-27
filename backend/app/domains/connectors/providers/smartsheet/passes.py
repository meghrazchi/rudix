"""Full pass and changes: one sheet after the other, a large one in several pages.

Smartsheet has no change feed that covers rows, comments, files, and shares, so both read every
chosen sheet; unchanged items cost no download and no embedding. The cursor holds the sheets
still to read and, per sheet, the ids of its items (no text, no people), so that the next run
can name what is gone. It survives a restart.

``sent`` holds the ids of the first sheet that were already handed out. The next page brings what
is not among them, so rows that change between two pages are neither skipped nor forgotten: what
was sent stays known, and the next run compares it with the sheet again.

Sheets that are gone or closed leave at the end of the pass, when it is certain that this account
could open at least one of the chosen sheets and workspaces.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.smartsheet.reader import Listed
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

# Beyond this a delta cannot name deletions and asks for a full pass.
MAX_KNOWN = 50_000
_KINDS = {"r": "rows", "f": "file"}

State = dict[str, Any]


@dataclass(frozen=True)
class Source:
    """What a pass needs from the adapter."""

    # The chosen sheets, and whether a chosen workspace could be opened.
    chosen: Callable[[], Awaitable[tuple[list[str], bool]]]
    # A whole sheet; ``True`` when it goes on with one it began. None: gone or closed.
    read: Callable[[str, bool], Awaitable[Listed | None]]
    # Told about every item that is handed out.
    keep: Callable[[Listed], None]
    page_size: int


def _short(item_id: str) -> str:
    kind, _, rest = item_id.partition(":")
    return f"{kind[0]}{rest.partition(':')[2]}"


def _ids(sheet_id: str, known: list[str]) -> list[str]:
    return [f"{_KINDS[k[0]]}:{sheet_id}:{k[1:]}" for k in known]


def _remember(state: State, sheet_id: str, sent: list[str]) -> None:
    """``sent`` begins with the sheet itself, which is known by its key."""
    held = sum(len(known) + 1 for known in state["known"].values())
    if held + len(sent) > MAX_KNOWN:
        state["partial"] = True
    else:
        state["known"] = {**state["known"], sheet_id: sent[1:]}


async def _begin(source: Source, phase: str) -> State:
    todo, opened = await source.chosen()
    return {"phase": phase, "todo": todo, "known": {}, "opened": opened}


async def _step(state: State, source: Source) -> tuple[Listed, list[str] | None]:
    """The next items of the first sheet; with all of its ids when it was read to its end."""
    sheet_id = state["todo"][0]
    sent: list[str] = state.pop("sent", [])
    listed = await source.read(sheet_id, bool(sent))
    done = set(sent)
    left = [entry for entry in listed or [] if _short(entry[0].provider_item_id) not in done]
    part = left[: source.page_size]
    source.keep(part)
    sent = sent + [_short(item.provider_item_id) for item, _ in part]
    state["opened"] = state["opened"] or listed is not None
    if len(left) > len(part):
        state["sent"] = sent
        return part, None
    state["todo"] = state["todo"][1:]
    if sent:
        _remember(state, sheet_id, sent)
    return part, sent if listed is not None else None


def _check_opened(state: State) -> None:
    if not state["opened"]:
        raise ConnectorPermissionError(
            "None of the chosen Smartsheet sheets and workspaces can be read by this account."
        )


async def full_page(cursor: State, source: Source) -> ItemPage:
    if "todo" not in cursor:
        return ItemPage(items=[], next_cursor=await _begin(source, "full"), has_more=True)
    if not cursor["todo"]:
        _check_opened(cursor)
        return ItemPage(items=[])
    state = dict(cursor)
    part, _ = await _step(state, source)
    return ItemPage(items=[item for item, _ in part], next_cursor=state, has_more=True)


async def delta_page(cursor: State, source: Source) -> DeltaPage:
    if cursor.get("phase") != "delta":
        if "known" not in cursor or cursor.get("partial"):
            return DeltaPage(full_pass_needed=True)
        old = dict(cursor["known"])
        total = sum(len(known) + 1 for known in old.values())
        state = {**await _begin(source, "delta"), "old": old, "total": total, "missing": 0}
        if state["todo"]:
            return DeltaPage(next_cursor=state, has_more=True)
        return _page(state, [], [])
    state = {**cursor, "old": dict(cursor["old"])}
    sheet_id = state["todo"][0]
    part, sent = await _step(state, source)
    gone: list[str] = []
    if sent is not None:
        there = set(sent)
        gone = _ids(sheet_id, [k for k in state["old"].pop(sheet_id, []) if k not in there])
    return _page(state, [DeltaItem(item.provider_item_id, item=item) for item, _ in part], gone)


def _page(state: State, items: list[DeltaItem], gone: list[str]) -> DeltaPage:
    ended = not state["todo"]
    if ended:
        _check_opened(state)
        # Gone, closed, not chosen, or not in a chosen workspace any more.
        for sheet_id, known in sorted(state["old"].items()):
            gone += [f"sheet:{sheet_id}", *_ids(sheet_id, known)]
    missing = state["missing"] + len(gone)
    if is_too_much_missing(missing, state["total"]):
        return DeltaPage(full_pass_needed=True)
    items += [DeltaItem(item_id, is_deleted=True) for item_id in gone]
    if not ended:
        return DeltaPage(items=items, next_cursor={**state, "missing": missing}, has_more=True)
    partial = bool(state.get("partial"))
    done: State = {
        "phase": "done",
        "known": state["known"],
        **({"partial": True} if partial else {}),
    }
    return DeltaPage(items=items, next_cursor=done, full_pass_needed=partial)
