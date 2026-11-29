"""Coverage round 2: organisation-config child rows with an unresolvable parent."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.core import cache_invalidation
from app.core.cache_invalidation import PENDING_INFO_KEY
from app.models.rag_profile import RagProfileVersion

pytestmark = pytest.mark.asyncio


async def test_child_config_row_without_resolvable_org_is_counted_unresolved(
    db_session: AsyncSession,
) -> None:
    before = cache_invalidation.CACHE_UNRESOLVED._value.get()
    orphan = RagProfileVersion(rag_profile_id=uuid4())
    db_session.sync_session.info.pop(PENDING_INFO_KEY, None)
    handled: list[bool] = []

    def collect(session: Session) -> None:
        handled.append(cache_invalidation._collect_org_config(session, orphan))

    await db_session.run_sync(collect)
    assert handled == [True]
    assert cache_invalidation.CACHE_UNRESOLVED._value.get() == before + 1
    assert db_session.info[PENDING_INFO_KEY]["org"] == set()
    await db_session.rollback()


async def test_unrelated_instance_is_not_org_config(db_session: AsyncSession) -> None:
    handled: list[bool] = []

    def collect(session: Session) -> None:
        handled.append(cache_invalidation._collect_org_config(session, object()))

    await db_session.run_sync(collect)
    assert handled == [False]
