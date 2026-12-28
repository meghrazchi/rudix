"""Every column the code uses exists after the migrations (PostgreSQL).

Most tests create their tables from the models, so they cannot notice a column that no
migration creates. On a real database every query of such a table fails.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import app.main  # noqa: F401  registers every model
from app.db.base import Base

pytestmark = [pytest.mark.asyncio, pytest.mark.requires_postgres]


async def test_migrations_create_every_column_of_the_models(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        rows = await session.execute(
            text(
                "SELECT table_name, column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema()"
            )
        )
        existing = {(table, column) for table, column in rows}
    expected = {
        (table.name, column.name)
        for table in Base.metadata.tables.values()
        for column in table.columns
    }
    assert len(expected) > 1000
    assert sorted(expected - existing) == []
