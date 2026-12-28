"""The full pass and the changes, one list page per call.

Full-pass cursor: {phase: "full", stage, at, started, people}
Delta cursor:     {phase: "delta", since, people} between runs; during a run also
                  {started, stage, at, removed, again}

``people`` is a fingerprint of the users and settings: when it changes, readers can change
without any record changing, so the next run is a full pass.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.pipedrive.client import (
    Params,
)
from app.domains.connectors.providers.pipedrive.normalizer import KINDS, parse_time, record_id
from app.domains.connectors.providers.pipedrive.reader import (
    Reader,
    is_gone,
    note_parent,
    page_v1,
    page_v2,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

PAGE_LIMIT = 25
FILE_PAGE_LIMIT = 100
OVERLAP = timedelta(minutes=10)
# More removals than this in one run are checked by a full pass instead of being believed.
MAX_DELTA_REMOVALS = 20
_MAX_FILE_PAGES = 5
# Most files can be mail attachments: so many list pages are read until one file is wanted.
_MAX_QUIET_PAGES = 10

# stage -> (object, path, record kind)
_FULL = (
    ("deals", "/api/v2/deals", "deal"),
    ("deals", "/api/v2/deals/archived", "deal"),
    ("organizations", "/api/v2/organizations", "organization"),
    ("leads", "/api/v1/leads", "lead"),
    ("leads", "/api/v1/leads/archived", "lead"),
    ("files", "/api/v1/files", "file"),
)
_DELTA = (
    ("deals", "/api/v2/deals", "deal"),
    ("deals", "/api/v2/deals", "deleted_deal"),
    *_FULL[1:5],
    ("notes", "/api/v1/notes", "note"),
    _FULL[5],
)


def _wanted(reader: Reader, name: str) -> bool:
    config = reader.config
    if name == "files":
        return config.include_files
    if name == "notes":
        return config.include_notes
    return name in config.objects


def _next_stage(reader: Reader, stages: tuple, stage: int) -> int | None:
    return next((i for i in range(stage, len(stages)) if _wanted(reader, stages[i][0])), None)


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def _list(
    reader: Reader,
    path: str,
    kind: str,
    at: Any,
    page_size: int,
    *,
    since: str | None = None,
) -> tuple[list[dict[str, Any]], Any]:
    limit = max(1, min(page_size, PAGE_LIMIT))
    params: dict[str, str | int] = {"limit": limit}
    if kind == "file":
        params["sort"] = "update_time DESC" if since else "id ASC"
    elif path.startswith("/api/v2/"):
        params.update(sort_by="id", sort_direction="asc")
        params["include_fields"] = "notes_count,files_count"
        if kind == "deleted_deal":
            params["status"] = "deleted"
        if since:
            params["updated_since"] = since
        return await page_v2(reader.client, path, params, at)
    elif kind == "note":
        params.update(sort="id ASC", updated_since=str(since))
    elif since and path == "/api/v1/leads":
        params["updated_since"] = since
    return await page_v1(reader.client, path, params, int(at or 0))


async def full_page(reader: Reader, cursor: Mapping[str, Any], page_size: int) -> ItemPage:
    directory = await reader.directory()
    if cursor.get("phase") != "full":
        # An empty first page: the stored cursor after a full pass is never empty.
        started = _stamp(datetime.now(UTC))
        first = {"phase": "full", "stage": 0, "at": None, "started": started}
        return ItemPage(
            items=[], next_cursor={**first, "people": directory.fingerprint}, has_more=True
        )
    stage = _next_stage(reader, _FULL, int(cursor["stage"]))
    if stage is None:
        return ItemPage(items=[])
    _, path, kind = _FULL[stage]
    at = cursor["at"] if stage == int(cursor["stage"]) else None
    items: list[NormalizedExternalItem] = []
    following: Any = None
    for _page in range(_MAX_QUIET_PAGES):
        rows, following = await _list(reader, path, kind, at, page_size)
        for row in rows:
            if (kind == "file" or not is_gone(kind, row)) and (
                item := await _item(reader, kind, row)
            ):
                items.append(item)
        if items or following is None:
            break
        at = following
    if following is None:
        upcoming = _next_stage(reader, _FULL, stage + 1)
        if upcoming is None:
            return ItemPage(items=items)
        stage = upcoming
    return ItemPage(
        items=items, next_cursor={**cursor, "stage": stage, "at": following}, has_more=True
    )


async def _item(reader: Reader, kind: str, row: Mapping[str, Any]) -> NormalizedExternalItem | None:
    """None for a file that is not wanted, and for something that cannot be read: one such
    record must not end every run. ``find_gone`` keeps what is still there."""
    try:
        if kind == "file":
            return await reader.build_file(row)
        return (await reader.build_record(kind, row))[0]
    except ConnectorContentError:
        return None


async def delta_page(reader: Reader, cursor: Mapping[str, Any], page_size: int) -> DeltaPage:
    directory = await reader.directory()
    state = dict(cursor)
    since_value = state.get("started") if state.get("phase") == "full" else state.get("since")
    if not since_value or not state.get("people"):
        return DeltaPage(full_pass_needed=True)
    if state.get("phase") == "full" or "stage" not in state:
        state = {
            "phase": "delta",
            "since": since_value,
            "people": state["people"],
            "started": _stamp(datetime.now(UTC)),
            "stage": 0,
            "at": None,
            "removed": 0,
            "again": state["people"] != directory.fingerprint,
        }
    since = parse_time(state["since"]) - OVERLAP
    stage = _next_stage(reader, _DELTA, int(state["stage"]))
    changes: list[DeltaItem] = []
    following: Any = None
    if stage is not None:
        _, path, kind = _DELTA[stage]
        at = state["at"] if stage == int(state["stage"]) else None
        rows, following = await _list(reader, path, kind, at, page_size, since=_stamp(since))
        if kind == "note":
            changes = await _noted(reader, rows)
        elif kind == "file":
            changes, following = await _files(reader, rows, since, following)
        else:
            if path.endswith("leads/archived"):
                rows = [row for row in rows if parse_time(row.get("update_time")) >= since]
            for row in rows:
                changes += await _changed(reader, kind.removeprefix("deleted_"), row)
    removed = [change for change in changes if change.is_deleted]
    state["removed"] += len(removed)
    if state["removed"] > MAX_DELTA_REMOVALS:
        state["again"] = True
        changes = [change for change in changes if not change.is_deleted]
    if stage is not None and following is None:
        upcoming = _next_stage(reader, _DELTA, stage + 1)
        stage = None if upcoming is None else upcoming
    if stage is None:
        done = {"phase": "delta", "since": state["started"], "people": directory.fingerprint}
        # Also when people changed since the first page of these changes.
        again = state["again"] or state["people"] != directory.fingerprint
        return DeltaPage(items=changes, next_cursor=done, full_pass_needed=again)
    return DeltaPage(
        items=changes, next_cursor={**state, "stage": stage, "at": following}, has_more=True
    )


async def _changed(reader: Reader, kind: str, row: Mapping[str, Any]) -> list[DeltaItem]:
    """A changed record and, when it has files, those: their readers follow the record."""
    key = record_id(kind, row.get("id"))
    if key is None:
        return []
    changes: list[DeltaItem] = []
    if gone := is_gone(kind, row):
        changes.append(DeltaItem(provider_item_id=f"{kind}:{key}", is_deleted=True))
    elif item := await _item(reader, kind, row):
        changes.append(DeltaItem(provider_item_id=item.provider_item_id, item=item))
    if kind == "lead" or not reader.config.include_files or not row.get("files_count"):
        return changes
    start: int | None = 0
    for _page in range(_MAX_FILE_PAGES):
        params: Params = {"limit": FILE_PAGE_LIMIT}
        try:
            files, start = await page_v1(
                reader.client, f"/api/v1/{kind}s/{key}/files", params, start or 0
            )
        except ConnectorContentError:
            break  # removed meanwhile; the next run reports it
        if gone:
            changes += [
                DeltaItem(provider_item_id=f"file:{file['id']}", is_deleted=True)
                for file in files
                if (links := reader.file_links(file)) and links[0] == (kind, key)
            ]
        else:
            changes += await _file_changes(reader, files)
        if start is None:
            break
    return changes


async def _file_changes(reader: Reader, rows: list[dict[str, Any]]) -> list[DeltaItem]:
    changes = []
    for row in rows:
        if row.get("active_flag") is False and (key := record_id("file", row.get("id"))):
            changes.append(DeltaItem(provider_item_id=f"file:{key}", is_deleted=True))
        elif item := await _item(reader, "file", row):
            changes.append(DeltaItem(provider_item_id=item.provider_item_id, item=item))
    return changes


async def _files(
    reader: Reader, rows: list[dict[str, Any]], since: datetime, following: Any
) -> tuple[list[DeltaItem], Any]:
    """Newest first: the list is read only as far as the last sync."""
    fresh = [row for row in rows if parse_time(row.get("update_time")) >= since]
    return await _file_changes(reader, fresh), following if len(fresh) == len(rows) else None


async def _noted(reader: Reader, notes: list[dict[str, Any]]) -> list[DeltaItem]:
    """Records whose notes changed, read again."""
    parents = dict.fromkeys(parent for note in notes if (parent := note_parent(note)))
    changes: list[DeltaItem] = []
    for kind, key in parents:
        if f"{kind}s" not in reader.config.objects or kind not in KINDS.values():
            continue
        # A record that is gone is reported by its own list or by the full pass.
        try:
            row = await reader.record(kind, key)
        except (ConnectorPermissionError, ConnectorContentError):
            continue  # a note on a record the connected person cannot open
        if row and (item := await _item(reader, kind, row)):
            changes.append(DeltaItem(provider_item_id=item.provider_item_id, item=item))
    return changes
