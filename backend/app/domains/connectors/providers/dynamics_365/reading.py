"""Pages of ids and changes, and the records behind the ids."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.domains.connectors.providers.dynamics_365.client import (
    DynamicsClient,
    DynamicsNotFoundError,
    DynamicsRequestError,
    DynamicsTooLargeError,
    Row,
    build_query,
    checked_id,
)
from app.domains.connectors.providers.dynamics_365.normalizer import Record
from app.domains.connectors.providers.dynamics_365.state import PassState
from app.domains.connectors.providers.dynamics_365.tables import (
    KIND_BY_LOGICAL_NAME,
    NOTES,
    NOTES_KIND,
    TABLES,
    Plan,
)

IDS_PER_QUERY = 50
NOTES_PER_PAGE = 200
MAX_NOTE_PAGES = 10
CHANGES_PER_PAGE = 1000
MARK_PAGE = 5000
# Calls of the walk in one page of the sync, so a large table does not cost many empty pages.
MARK_CALLS = 10
_OWNER = ("modifiedon", "_owninguser_value", "_owningteam_value", "_owningbusinessunit_value")
_WITH_FORMATTED = 'odata.include-annotations="OData.Community.Display.V1.FormattedValue"'


@dataclass(frozen=True)
class FoundIds:
    """One page of a task: ids to read, ids that are gone, and what comes next."""

    ids: tuple[tuple[str, str], ...]
    following: str | None
    gone: tuple[str, ...] = ()
    delta_query: str | None = None


def _all(*conditions: str) -> str:
    return " and ".join(condition for condition in conditions if condition)


def _wanted(kind: str, cutoff: str | None) -> str:
    """Which records of a table are items."""
    table = TABLES[kind]
    recent = f"modifiedon ge {cutoff}" if cutoff and table.has_history else ""
    return _all(table.condition, recent)


async def mark_page(client: DynamicsClient, state: PassState, kind: str) -> FoundIds:
    """Walks a table for its change link; the rows themselves come from the listing."""
    table = TABLES[kind]
    query = state.following or build_query(select=table.key)
    for _ in range(MARK_CALLS):
        page = await client.rows(
            table.entity_set, query, "odata.track-changes", f"odata.maxpagesize={MARK_PAGE}"
        )
        if page.next_query is None:
            return FoundIds((), None, delta_query=page.delta_query)
        query = page.next_query
    return FoundIds((), query)


async def listed_page(
    client: DynamicsClient, state: PassState, kind: str, *, limit: int, modified_only: bool
) -> FoundIds:
    """Ids of all wanted records, or of all records changed since the last pass."""
    table = TABLES[kind]
    if modified_only:
        condition = f"modifiedon ge {state.since}"
    else:
        condition = _wanted(kind, state.cutoff)
    options = {"select": table.key, "orderby": table.key}
    query = build_query(**(options | ({"filter": condition} if condition else {})))
    page = await client.rows(
        table.entity_set, state.following or query, f"odata.maxpagesize={limit}"
    )
    ids = tuple((kind, checked_id(row.get(table.key))) for row in page.rows)
    return FoundIds(ids, page.next_query)


async def changes_page(client: DynamicsClient, state: PassState, kind: str) -> FoundIds | None:
    """Changed and deleted ids since the last pass; None when the change link has ended."""
    table = TABLES[kind]
    try:
        page = await client.rows(
            table.entity_set,
            state.following or state.links[kind],
            f"odata.maxpagesize={CHANGES_PER_PAGE}",
        )
    except (DynamicsRequestError, DynamicsNotFoundError):
        return None
    if page.next_query is None and page.delta_query is None:
        return None
    ids, gone = [], []
    for row in page.rows:
        if "reason" in row:
            gone.append(checked_id(row.get("id")))
        else:
            ids.append((kind, checked_id(row.get(table.key))))
    return FoundIds(tuple(ids), page.next_query, tuple(gone), page.delta_query)


async def noted_page(client: DynamicsClient, state: PassState, *, limit: int) -> FoundIds:
    """The records of notes that were written or changed since the last pass."""
    kinds = {TABLES[kind].logical_name for kind, plan in state.plans.items() if plan.with_notes}
    chosen = " or ".join(f"objecttypecode eq '{name}'" for name in sorted(kinds))
    query = build_query(
        select="annotationid,objecttypecode,_objectid_value",
        filter=f"modifiedon ge {state.since} and ({chosen})",
        orderby=NOTES.key,
    )
    page = await client.rows(
        NOTES.entity_set, state.following or query, f"odata.maxpagesize={limit}"
    )
    ids = {
        (KIND_BY_LOGICAL_NAME[str(row["objecttypecode"])], checked_id(row["_objectid_value"]))
        for row in page.rows
        if row.get("objecttypecode") in kinds and row.get("_objectid_value")
    }
    return FoundIds(tuple(sorted(ids)), page.next_query)


async def read_records(
    client: DynamicsClient,
    plans: dict[str, Plan],
    kind: str,
    ids: Sequence[str],
    cutoff: str | None,
) -> dict[str, Record]:
    """The wanted ones of the records, by id, with their notes."""
    plan = plans[kind]
    found: dict[str, Record] = {}
    for start in range(0, len(ids), IDS_PER_QUERY):
        rows = await _rows(client, plan, ids[start : start + IDS_PER_QUERY], cutoff)
        notes: dict[str, Record] = {}
        if plan.with_notes and rows:
            notes = await _notes(client, plans[NOTES_KIND], sorted(rows))
        for record_id, (row, complete) in rows.items():
            noted = notes.get(record_id)
            found[record_id] = Record(
                row,
                noted.notes if noted else (),
                notes_missing=noted is not None and noted.notes_missing,
                text_missing=not complete,
            )
    return found


async def _rows(
    client: DynamicsClient,
    plan: Plan,
    ids: Sequence[str],
    cutoff: str | None,
    *,
    short: bool = False,
) -> dict[str, tuple[Row, bool]]:
    """Rows by id, and whether they are complete. Too large an answer is asked for in halves;
    a single record that is still too large comes without its long texts."""
    table = plan.table
    rich = {column.name for column in table.columns if column.rich}
    columns = [name for name in plan.columns if not (short and name in rich)]
    chosen = " or ".join(f"{table.key} eq {record_id}" for record_id in ids)
    query = build_query(
        select=",".join([table.key, *_OWNER, *columns]),
        filter=_all(f"({chosen})", _wanted(plan.kind, cutoff)),
    )
    try:
        rows = [row async for row in client.all_rows(table.entity_set, query, _WITH_FORMATTED)]
    except DynamicsTooLargeError:
        if short:
            raise
        if len(ids) == 1:
            return await _rows(client, plan, ids, cutoff, short=True)
        half = len(ids) // 2
        first = await _rows(client, plan, ids[:half], cutoff)
        return first | await _rows(client, plan, ids[half:], cutoff)
    wanted = set(ids)
    return {
        record_id: (row, not short)
        for row in rows
        if (record_id := checked_id(row.get(table.key))) in wanted
    }


async def _notes(client: DynamicsClient, plan: Plan, ids: Sequence[str]) -> dict[str, Record]:
    """The notes of records. One record with more than can be read keeps its first ones."""
    chosen = " or ".join(f"_objectid_value eq {record_id}" for record_id in ids)
    query: str | None = build_query(
        select=",".join([NOTES.key, "_objectid_value", "createdon", "modifiedon", *plan.columns]),
        filter=chosen,
        orderby=NOTES.key,
    )
    notes: dict[str, list[Row]] = {record_id: [] for record_id in ids}
    pages = 0
    try:
        while query is not None:
            if pages == MAX_NOTE_PAGES:
                raise DynamicsTooLargeError("There are too many notes.")
            page = await client.rows(NOTES.entity_set, query, f"odata.maxpagesize={NOTES_PER_PAGE}")
            pages += 1
            for row in page.rows:
                notes[checked_id(row.get("_objectid_value"))].append(row)
            query = page.next_query
    except DynamicsTooLargeError:
        if len(ids) > 1:
            half = len(ids) // 2
            first = await _notes(client, plan, ids[:half])
            return first | await _notes(client, plan, ids[half:])
    missing = query is not None
    return {key: Record({}, tuple(rows), notes_missing=missing) for key, rows in notes.items()}
