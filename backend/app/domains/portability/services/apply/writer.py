"""Idempotent batch inserts for the import (R17-07).

``insert_ignore`` keys every insert on the table's own unique constraints: a batch that ran
before (a retry after a crash) inserts nothing the second time. PostgreSQL and SQLite share the
same ``ON CONFLICT DO NOTHING`` form; any other dialect gets a plain insert.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import Table, insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession


def insert_statement(dialect_name: str, table: Table) -> Any:
    if dialect_name == "postgresql":
        return pg_insert(table).on_conflict_do_nothing()
    if dialect_name == "sqlite":
        return sqlite_insert(table).on_conflict_do_nothing()
    return insert(table)


def group_by_keys(rows: Iterable[Mapping[str, Any]]) -> list[list[Mapping[str, Any]]]:
    """Rows with the same column set go together: one executemany per set."""
    groups: dict[frozenset[str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[frozenset(row)].append(row)
    return list(groups.values())


async def insert_rows(session: AsyncSession, table: Table, rows: list[dict[str, Any]]) -> None:
    dialect = session.get_bind().dialect.name
    for group in group_by_keys(rows):
        await session.execute(insert_statement(dialect, table), [dict(r) for r in group])
