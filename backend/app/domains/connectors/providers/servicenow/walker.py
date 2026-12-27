"""Walks a table without losing rows: by (time, sys_id) from the last row seen, no offsets.

A row that changes while a pass runs moves to the end of the order and is read there. Rows the
account may not see are skipped without being taken for the end. The last row of each page is
looked up again by its exact time: when it is not found there but did not change, ServiceNow reads our
times in another time zone, and the pass stops with an error instead of losing rows.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.domains.connectors.providers.servicenow.client import (
    ResponseTooLargeError,
    ServiceNowClient,
    TablePage,
    query_not_applied,
)
from app.domains.connectors.providers.servicenow.query import (
    Condition,
    Row,
    after,
    at_least,
    equals,
    one_of,
    value_of,
)
from app.domains.connectors.services.provider_adapter import ConnectorContentError

UPDATED = "sys_updated_on"
CREATED = "sys_created_on"
# Rows in one look for the next visible one; more hidden rows in a row than this is an error.
PROBE_LIMIT = 10_000
READ_LIMIT = 1_000
MAX_READ_ROWS = 50_000
IDS_PER_QUERY = 50


class HiddenRowsError(ConnectorContentError):
    """The account may not see the rows that match, so the pass cannot go on safely."""


@dataclass(frozen=True)
class Position:
    """A row in the order (time, id). ``pending``: the row itself was not returned yet."""

    time: str
    sys_id: str
    pending: bool = False


@dataclass(frozen=True)
class Walk:
    table: str
    conditions: tuple[Condition, ...]
    fields: tuple[str, ...]
    time_field: str = UPDATED
    # Large fields, left out for a single record that is over the size limit.
    body_fields: frozenset[str] = frozenset()
    display: bool = False


@dataclass(frozen=True)
class WalkPage:
    rows: list[Row]
    # None at the end of the table.
    next_position: Position | None
    oversized: frozenset[str] = field(default_factory=frozenset)


def _position(row: Row, walk: Walk, *, pending: bool = False) -> Position:
    return Position(
        value_of(row, walk.time_field) or "", value_of(row, "sys_id") or "", pending=pending
    )


async def next_page(
    client: ServiceNowClient, walk: Walk, position: Position | None, limit: int
) -> WalkPage:
    """The rows after ``position``, and where to go on."""
    rows: list[Row] = []
    oversized: frozenset[str] = frozenset()
    conditions = walk.conditions
    if position is not None:
        await _require_same_clock(client, walk, position)
        start = at_least if position.pending else after
        ties = (
            *conditions,
            equals(walk.time_field, position.time),
            start("sys_id", position.sys_id),
        )
        page, oversized = await _fetch(client, walk, ties, ("sys_id",), limit)
        rows += page.rows
        if not page.is_last:
            onward = await _onward(client, walk, ties, ("sys_id",), page)
            if onward == position:
                raise query_not_applied(walk.table)
            return WalkPage(rows, onward, oversized)
        conditions = (*conditions, after(walk.time_field, position.time))
    order = (walk.time_field, "sys_id")
    page, more = await _fetch(client, walk, conditions, order, limit)
    rows += page.rows
    oversized |= more
    if page.is_last:
        return WalkPage(rows, None, oversized)
    return WalkPage(rows, await _onward(client, walk, conditions, order, page), oversized)


async def _onward(
    client: ServiceNowClient,
    walk: Walk,
    conditions: Sequence[Condition],
    order: Sequence[str],
    page: TablePage,
) -> Position:
    """The last row of a page, or the next visible row when the page shows none."""
    if page.rows:
        return _position(page.rows[-1], walk)
    probe = await client.get_rows(
        walk.table, conditions, fields=(walk.time_field,), order=order, limit=PROBE_LIMIT
    )
    if probe.rows:
        return _position(probe.rows[0], walk, pending=True)
    raise HiddenRowsError(
        f"The connected ServiceNow account cannot see the matching records of '{walk.table}'"
    )


async def _fetch(
    client: ServiceNowClient,
    walk: Walk,
    conditions: Sequence[Condition],
    order: Sequence[str],
    limit: int,
) -> tuple[TablePage, frozenset[str]]:
    """One page, with fewer rows when it is too large; one record alone loses its body."""
    while True:
        try:
            page = await client.get_rows(
                walk.table,
                conditions,
                fields=(*walk.fields, walk.time_field),
                order=order,
                limit=limit,
                display=walk.display,
            )
            return page, frozenset()
        except ResponseTooLargeError:
            if limit == 1:
                break
            limit = max(1, limit // 4)
    page = await client.get_rows(
        walk.table,
        conditions,
        fields=(*(name for name in walk.fields if name not in walk.body_fields), walk.time_field),
        order=order,
        limit=1,
        display=walk.display,
    )
    return page, frozenset(value_of(row, "sys_id") or "" for row in page.rows)


async def _require_same_clock(client: ServiceNowClient, walk: Walk, position: Position) -> None:
    """A row must be found at the time it was returned with, unless it changed since."""
    key = equals("sys_id", position.sys_id)
    found = await client.get_rows(
        walk.table,
        [equals(walk.time_field, position.time), key],
        fields=(),
        order=("sys_id",),
        limit=1,
    )
    if found.rows:
        return
    now = await client.get_rows(
        walk.table, [key], fields=(walk.time_field,), order=("sys_id",), limit=1
    )
    if any(value_of(row, walk.time_field) == position.time for row in now.rows):
        raise query_not_applied(walk.table)


async def require_utc(client: ServiceNowClient, table: str, time_field: str) -> None:
    """Prove with the newest visible row that times in a query are read as UTC.

    Without this, a delta of an account in another time zone would find nothing and look
    successful.
    """
    walk = Walk(table, (), (), time_field)
    order = (time_field, "sys_id")
    page = await client.get_rows(table, (), fields=(), order=order, limit=1, descending=True)
    if not page.rows and not page.is_last:
        page = await client.get_rows(
            table, (), fields=(), order=order, limit=PROBE_LIMIT, descending=True
        )
    if not page.rows:
        if page.total:
            raise HiddenRowsError(
                f"The connected ServiceNow account cannot see the records of '{table}'"
            )
        return
    await _require_same_clock(client, walk, _position(page.rows[0], walk))


@dataclass(frozen=True)
class ReadResult:
    rows: list[Row]
    # False when some matching rows were hidden or left unread.
    complete: bool


async def read_all(
    client: ServiceNowClient, table: str, conditions: Sequence[Condition], fields: Sequence[str]
) -> ReadResult:
    """All visible rows of a small table, and whether that is every matching row."""
    rows: list[Row] = []
    complete = True
    last: str | None = None
    while True:
        onward = [after("sys_id", last)] if last else []
        page = await client.get_rows(
            table, [*conditions, *onward], fields=fields, order=("sys_id",), limit=READ_LIMIT
        )
        rows += page.rows
        complete = complete and len(page.rows) == min(page.total, page.limit)
        if page.is_last:
            return ReadResult(rows, complete)
        if not page.rows or len(rows) >= MAX_READ_ROWS:
            return ReadResult(rows, False)
        last = value_of(page.rows[-1], "sys_id")


async def read_by_ids(
    client: ServiceNowClient, table: str, field_name: str, ids: Sequence[str], fields: Sequence[str]
) -> ReadResult:
    """``read_all`` for a list of values of any length."""
    rows: list[Row] = []
    complete = True
    wanted = sorted(set(ids))
    for start in range(0, len(wanted), IDS_PER_QUERY):
        part = await read_all(
            client, table, [one_of(field_name, wanted[start : start + IDS_PER_QUERY])], fields
        )
        rows += part.rows
        complete = complete and part.complete
    return ReadResult(rows, complete)
