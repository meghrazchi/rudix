"""Parent checks of an import: a row is written only when its parents were imported (R17-07).

Foreign key constraints ignore row-level security, and with ``preserve`` ids an archive can name
the id of a row that belongs to another organization. So before a row is inserted, every
foreign key to an exported (organization data) table is looked up among the NEW organization's
own rows, through the registry scope. A row whose parent is not there is skipped and counted,
never written. Users, the organization row, and instance tables are handled elsewhere (the
identity map, the target organization, and the reference checks).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Table, select

from app.domains.portability.registry import Policy, get_entry, table_names
from app.domains.portability.services.apply.env import Run
from app.domains.portability.services.apply.ids import parse_uuid
from app.domains.portability.services.apply.scope import scope_filter

IN_BATCH = 500
HANDLED_ELSEWHERE = frozenset({"organizations", "users"})


@dataclass(frozen=True, slots=True)
class Link:
    column: str
    parent: str
    parent_column: str


def links_for(tables: Mapping[str, Table], name: str) -> list[Link]:
    """Foreign keys of ``name`` that must resolve to rows of the imported organization."""
    found: list[Link] = []
    for column in tables[name].columns:
        for fk in column.foreign_keys:
            parent = fk.column.table.name
            if parent in HANDLED_ELSEWHERE or parent not in table_names():
                continue
            if get_entry(parent).policy is not Policy.EXPORT:
                continue
            found.append(Link(column.key, parent, fk.column.key))
    return found


def norm_id(value: Any) -> Any:
    """Ids travel as text in the archive and as UUID after a remap: compare them as UUID."""
    parsed = parse_uuid(value)
    return value if parsed is None else parsed


async def _present(run: Run, link: Link, values: set[Any]) -> set[Any]:
    parent = run.env.tables[link.parent]
    clause = scope_filter(parent, run.new_org, run.env.tables)
    pk = parent.columns[link.parent_column]
    ordered = sorted((norm_id(v) for v in values), key=str)
    found: set[Any] = set()
    async with run.tenant_session() as session:
        for start in range(0, len(ordered), IN_BATCH):
            stmt = select(pk).where(pk.in_(ordered[start : start + IN_BATCH]), clause)
            found.update(r[0] for r in await session.execute(stmt))
    return found


async def missing_parents(run: Run, link: Link, values: set[Any]) -> set[Any]:
    """The values of ``values`` that are not a row of the imported organization."""
    if not values:
        return set()
    return {norm_id(v) for v in values} - await _present(run, link, values)


async def keep_linked(
    run: Run, name: str, rows: list[dict[str, Any]], deferred: frozenset[str]
) -> list[dict[str, Any]]:
    """The rows whose (non deferred) parents are all imported; the others are counted."""
    kept = rows
    for link in links_for(run.env.tables, name):
        if link.column in deferred or not kept:
            continue
        values = {r[link.column] for r in kept if r.get(link.column) is not None}
        gone = await missing_parents(run, link, values)
        if gone:
            kept = [r for r in kept if norm_id(r.get(link.column)) not in gone]
    run.state.add("fk_skipped", len(rows) - len(kept))
    return kept
