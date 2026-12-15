"""Primary-key collisions with the target database decide the ID mode (R17-06).

IDs are preserved when no imported row id exists on the target, which keeps ids embedded in
JSON columns, Qdrant and Neo4j valid; any collision selects remap mode (deterministic UUIDv5
from the new organization id and the old id, applied by the apply step). Identity tables are
matched by email instead, and the organization row always gets a new id.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine, Mapping
from typing import Any

from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.portability.registry import Scope, get_entry
from app.domains.portability.services.import_.schemas import IdMode
from app.domains.portability.services.import_.sinks import RowSink

Runner = Callable[[Coroutine[Any, Any, Any]], Any]


def collision_key(table: Table) -> str | None:
    """The single primary key column of a table that is checked, else None."""
    entry = get_entry(table.name)
    if entry.scope not in (Scope.TENANT, Scope.TENANT_CHILD) or table.name == "organizations":
        return None
    keys = list(table.primary_key.columns)
    return keys[0].name if len(keys) == 1 else None


class CollisionSink(RowSink):
    def __init__(self, run: Runner, session: AsyncSession, tables: Mapping[str, Table]) -> None:
        self._run = run
        self._session = session
        self._tables = tables
        self.counts: dict[str, int] = {}

    def rows(self, table: str, batch: list[dict[str, Any]]) -> None:
        key = collision_key(self._tables[table])
        if key is None:
            return
        ids = [row[key] for row in batch if row.get(key) is not None]
        if ids:
            found = self._run(self._existing(self._tables[table], key, ids))
            if found:
                self.counts[table] = self.counts.get(table, 0) + found

    async def _existing(self, table: Table, key: str, ids: list[Any]) -> int:
        column = table.columns[key]
        result = await self._session.execute(select(column).where(column.in_(ids)))
        return len(result.all())

    @property
    def id_mode(self) -> IdMode:
        return "remap" if self.counts else "preserve"
