"""SQL over JSON list columns: PostgreSQL text and SQLite results (1.9.0)."""

from __future__ import annotations

from typing import Any, cast

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.json_lists import json_elements, json_list_contains

TABLE = sa.table("t", sa.column("plain", sa.JSON()), sa.column("binary", JSONB()))


class _Session:
    def __init__(self, dialect: Dialect) -> None:
        self.dialect = dialect

    def get_bind(self) -> Any:
        return self


def _sql(statement: Any) -> str:
    return " ".join(str(statement.compile(dialect=postgresql.dialect())).split())


def _postgresql() -> AsyncSession:
    return cast(AsyncSession, _Session(postgresql.dialect()))


def test_postgresql_uses_containment_for_jsonb_and_elements_for_json() -> None:
    session = _postgresql()
    contains = _sql(sa.select(TABLE).where(json_list_contains(session, TABLE.c.binary, "a")))
    assert 't."binary" @> ' in contains
    assert "json_array_elements_text" not in contains
    searched = _sql(sa.select(TABLE).where(json_list_contains(session, TABLE.c.plain, "a")))
    assert "EXISTS (SELECT 1 FROM json_array_elements_text(t.plain)" in searched
    listed = _sql(sa.select(json_elements(session, TABLE.c.plain).c.value))
    assert "json_array_elements_text(t.plain)" in listed


@pytest.mark.parametrize(("value", "found"), [("a", True), ("c", False), ("a,b", False)])
async def test_sqlite_finds_whole_elements(
    db_session: AsyncSession, value: str, found: bool
) -> None:
    row = sa.select(sa.literal('["a", "b"]', sa.Text()).label("plain")).subquery()
    column = sa.type_coerce(row.c.plain, sa.Text())
    hits = await db_session.scalar(
        sa.select(sa.func.count())
        .select_from(row)
        .where(json_list_contains(db_session, column, value))
    )
    assert bool(hits) is found
