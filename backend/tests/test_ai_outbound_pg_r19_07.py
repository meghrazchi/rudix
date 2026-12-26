"""The outbound guard on PostgreSQL (1.9.0, R19-07): server-side limits and a busy worker."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from time import monotonic
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.ai_security import gate, ingest, outbound_guard
from app.application.ai_security.emit import enqueue_events
from app.application.ai_security.outbound_guard import check
from app.application.ai_security.outbound_texts import ready
from app.core.config import settings
from app.models.ai_activity import AiActivityEvent
from app.models.organization import Organization
from app.models.user import User
from tests.ai_outbound_support import add_policy, guard_audit
from tests.ai_security_support import activity, make_org, stored_events

pytestmark = pytest.mark.requires_postgres
Factory = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    gate.forget_all()
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", True)
    yield
    gate.forget_all()


@pytest.fixture
async def org_id(pg_session_factory: Factory) -> AsyncIterator[UUID]:
    async with pg_session_factory() as session:
        org, _ = await make_org(session)
        found = org.id
        await session.commit()
    yield found
    async with pg_session_factory() as session:
        await session.execute(delete(Organization).where(Organization.id == found))
        await session.execute(
            delete(AiActivityEvent).where(AiActivityEvent.organization_id == found)
        )
        await session.commit()


async def test_a_slow_database_is_stopped_and_the_callers_work_survives(
    pg_session_factory: Factory, org_id: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ai_security_inline_timeout_ms", 300)

    async def slow(session: AsyncSession, *_: Any) -> Any:
        await session.execute(text("SELECT pg_sleep(20)"))

    monkeypatch.setattr(outbound_guard, "load_plan", slow)
    async with pg_session_factory() as session:
        await session.execute(text("SET LOCAL statement_timeout = '17s'"))
        await session.execute(
            text("UPDATE organizations SET name = 'Mine' WHERE id = :id"), {"id": org_id}
        )
        started = monotonic()
        # ``end_reads`` is off: the caller has written something, so nothing may commit it.
        verdict = await check(
            session, org_id, activity(kind="send"), ready(["Words"]), point="external_tool"
        )
        assert monotonic() - started < 5
        assert verdict is not None and verdict.refused and verdict.unchecked
        limit = await session.scalar(text("SELECT current_setting('statement_timeout')"))
        assert limit == "17s"
        async with pg_session_factory() as other:
            query = text("SELECT name FROM organizations WHERE id = :id")
            assert await other.scalar(query, {"id": org_id}) != "Mine"
            await session.commit()
            await other.rollback()
            assert await other.scalar(query, {"id": org_id}) == "Mine"
            assert len(await guard_audit(other, org_id)) == 1


@pytest.mark.parametrize(("allowed", "refused"), [(3, False), (2, True)])
@pytest.mark.parametrize("stored", ["before", "between"])
async def test_an_event_that_is_stored_meanwhile_counts_once(
    pg_session_factory: Factory,
    org_id: UUID,
    monkeypatch: pytest.MonkeyPatch,
    allowed: int,
    refused: bool,
    stored: str,
) -> None:
    async with pg_session_factory() as session:
        actor = await session.scalar(select(User.id).where(User.organization_id == org_id))
        run = {"actor_user_id": actor, "tool_name": "documents.delete"}
        await add_policy(
            session, org_id, "mass_destructive_writes", thresholds={"max_operations": allowed}
        )
        for _ in range(2):
            await enqueue_events(session, org_id, [activity(kind="tool_delete", **run)])
        await session.commit()

    async def store() -> None:
        assert await ingest.ingest_batch(org_id, session_factory=pg_session_factory) == 2

    if stored == "before":
        await store()
    else:
        detect = outbound_guard.detect

        async def overtaken(*args: Any, **kwargs: Any) -> Any:
            await store()
            return await detect(*args, **kwargs)

        monkeypatch.setattr(outbound_guard, "detect", overtaken)
    async with pg_session_factory() as session:
        verdict = await check(
            session,
            org_id,
            activity(kind="tool_delete", **run),
            ready(["id"]),
            point="tool",
            delivery=False,
            emit_refusal=False,
        )
        await session.commit()
        assert len(await stored_events(session, org_id)) == 2
    assert verdict is not None and not verdict.unchecked and verdict.refused is refused
