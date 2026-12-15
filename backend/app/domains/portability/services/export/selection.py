"""Row selection of the relational export (R17-04).

Every statement is derived from the registry, never from client input:

- ``tenant`` tables: ``organization_id = :org`` (``organizations`` itself: ``id = :org``);
- ``tenant_child`` tables: the first registry parent hop must lead to a selected parent row
  (the parent's own scope is applied recursively), so a child is selected through its parent
  join path and never by a list of IDs;
- ``identity`` tables: members only, through the registry ``via`` membership table;
- optional date range and result exclusions from ``ExportOptions``.

Rows are read in primary-key order with keyset pagination, so a batch never skips or repeats
a row and memory stays bounded by the batch size.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Table, and_, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.registry import Scope, get_entry
from app.domains.portability.services.export.options import HISTORY_DATE_COLUMNS, ExportOptions

MAX_PARENT_DEPTH = 8


class SelectionError(Exception):
    """The registry cannot be turned into a scoped statement (a programming error)."""


def _single_pk(table: Table) -> Any:
    keys = list(table.primary_key.columns)
    if len(keys) != 1:
        raise SelectionError(f"table {table.name} has no single primary key")
    return keys[0]


def _date_clause(table: Table, options: ExportOptions) -> ColumnElement[bool] | None:
    spec = HISTORY_DATE_COLUMNS.get(table.name)
    if spec is None or spec[0] not in options.date_scopes or not options.has_date_filter:
        return None
    column = table.c[spec[1]]
    parts: list[ColumnElement[bool]] = []
    if options.date_from is not None:
        parts.append(column >= options.date_from)
    if options.date_to is not None:
        parts.append(column <= options.date_to)
    return and_(*parts)


def scope_predicate(
    name: str,
    organization_id: UUID,
    tables: Mapping[str, Table],
    options: ExportOptions,
    *,
    _depth: int = 0,
) -> ColumnElement[bool]:
    """The WHERE clause that selects exactly ``name``'s rows of one organization."""
    if _depth > MAX_PARENT_DEPTH:
        raise SelectionError("parent chain is too deep")
    entry = get_entry(name)
    table = tables[name]
    parts: list[ColumnElement[bool]]
    if entry.scope is Scope.TENANT_CHILD:
        parts = [_child_clause(entry.parent, table, organization_id, tables, options, _depth)]
    elif entry.scope is Scope.IDENTITY and entry.via is not None:
        via_table = tables[entry.via.table]
        members = select(via_table.c[entry.via.column]).where(
            scope_predicate(entry.via.table, organization_id, tables, options, _depth=_depth + 1)
        )
        parts = [_single_pk(table).in_(members)]
    elif "organization_id" in table.c:
        parts = [table.c.organization_id == organization_id]
    elif name == "organizations":
        parts = [table.c.id == organization_id]
    else:
        raise SelectionError(f"table {name} has no organization scope")
    date = _date_clause(table, options)
    if date is not None:
        parts.append(date)
    return and_(*parts)


def _child_clause(
    hops: Sequence[Any],
    table: Table,
    organization_id: UUID,
    tables: Mapping[str, Table],
    options: ExportOptions,
    depth: int,
) -> ColumnElement[bool]:
    """A child row belongs to the organization when its first parent does.

    The registry ``parent`` tuple is a chain (child -> parent -> grandparent ...) ending at a
    table with an organization column. Each parent is itself a registry table, so selecting
    through the first hop and recursing on the parent's own scope walks the whole chain
    (including any history filter on an intermediate table).
    """
    if not hops:
        raise SelectionError(f"child table {table.name} has no parent path")
    hop = hops[0]
    parent = tables[hop.parent_table]
    parent_rows = select(_single_pk(parent)).where(
        scope_predicate(hop.parent_table, organization_id, tables, options, _depth=depth + 1)
    )
    return table.c[hop.fk_column].in_(parent_rows)  # type: ignore[no-any-return]


def _after(columns: Sequence[Any], last: Sequence[Any]) -> ColumnElement[bool]:
    if len(columns) == 1:
        return columns[0] > last[0]  # type: ignore[no-any-return]
    return tuple_(*columns) > tuple_(
        *(literal(v, c.type) for c, v in zip(columns, last, strict=True))
    )


async def iter_batches(
    session: AsyncSession,
    table: Table,
    names: Sequence[str],
    predicate: ColumnElement[bool],
    batch_size: int,
) -> AsyncIterator[list[dict[str, Any]]]:
    """Yield batches of rows (``names`` columns) in primary-key order, keyset paginated."""
    pk = list(table.primary_key.columns)
    selected = [table.c[n] for n in dict.fromkeys([*names, *(c.name for c in pk)])]
    last: list[Any] | None = None
    while True:
        statement = select(*selected).where(predicate).order_by(*pk).limit(batch_size)
        if last is not None:
            statement = statement.where(_after(pk, last))
        rows = (await session.execute(statement)).mappings().all()
        if not rows:
            return
        batch = [dict(row) for row in rows]
        last = [batch[-1][c.name] for c in pk]
        yield batch
        if len(rows) < batch_size:
            return
