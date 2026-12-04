"""Migration 20261203_0003 (R12-03) on a migrated PostgreSQL database.

After ``alembic upgrade head`` the table has exactly one provider CHECK constraint, under
the name the migration drops and re-creates, and it accepts ``rerank``.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.requires_postgres


async def test_provider_constraint_was_replaced_not_duplicated(pg_session: AsyncSession) -> None:
    rows = (
        await pg_session.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                "WHERE conrelid = 'org_provider_credentials'::regclass AND contype = 'c' "
                "AND pg_get_constraintdef(oid) LIKE '%provider%'"
            )
        )
    ).all()
    assert [name for name, _ in rows] == ["ck_org_provider_credentials_provider_allowed"]
    assert "'rerank'" in rows[0][1]
