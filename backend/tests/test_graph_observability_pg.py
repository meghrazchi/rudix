"""The graph health numbers can be read on PostgreSQL.

Two reads used to run at the same time on the session of the request. PostgreSQL refuses that,
while the SQLite tests did not notice it, so the page always failed on a real database.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.interfaces.http.admin_graph_observability import _gather_metrics

pytestmark = [pytest.mark.asyncio, pytest.mark.requires_postgres]


async def test_all_numbers_are_read_with_one_new_session(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    now = datetime.now(UTC)
    async with pg_session_factory() as session:
        extraction, entities, relations, queries = await _gather_metrics(
            db=session, organization_id=uuid4(), from_dt=now - timedelta(days=30), to_dt=now
        )
    assert extraction.success_rate is None
    assert queries.failure_rate is None
    assert entities is not None
    assert relations is not None
