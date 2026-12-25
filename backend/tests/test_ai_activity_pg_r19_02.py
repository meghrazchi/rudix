"""Activity events on PostgreSQL (1.9.0, R19-02): partitions, RLS, and concurrent workers."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.ai_security import gate, ingest
from app.application.ai_security.emit import enqueue_events
from app.core.config import settings
from app.db.ai_activity_partitions import drop_event_partition, ensure_event_partition
from app.models.ai_activity import AiActivityEvent
from app.models.organization import Organization
from app.models.outbox import OutboxMessage
from tests.ai_security_support import activity, make_org, stored_events
from tests.conftest import RlsProbe

pytestmark = pytest.mark.requires_postgres

# Months no migration has created a partition for.
FAR = datetime(2031, 5, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fresh_gate() -> Iterator[None]:
    gate.forget_all()
    yield
    gate.forget_all()


def _event(org_id: UUID, at: datetime, sequence: int = 1) -> AiActivityEvent:
    return AiActivityEvent(
        organization_id=org_id,
        occurred_at=at,
        sequence=sequence,
        idempotency_key=f"pg:{sequence}",
        surface="web",
        kind="prompt",
    )


async def _partition_of(session: AsyncSession, org_id: UUID) -> set[str]:
    rows = await session.execute(
        text("SELECT tableoid::regclass::text FROM ai_activity_events WHERE organization_id = :o"),
        {"o": org_id},
    )
    return set(rows.scalars().all())


async def test_the_migration_leaves_this_month_ready(pg_session: AsyncSession) -> None:
    org, _ = await make_org(pg_session)
    now = datetime.now(UTC)
    pg_session.add(_event(org.id, now))
    await pg_session.flush()
    assert await _partition_of(pg_session, org.id) == {f"ai_activity_events_p{now:%Y%m}"}
    conn = await pg_session.connection()
    assert await ensure_event_partition(conn, now.date().replace(day=1)) is False


async def test_late_partition_takes_its_rows_out_of_the_default(pg_session: AsyncSession) -> None:
    org, _ = await make_org(pg_session)
    pg_session.add_all([_event(org.id, FAR), _event(org.id, FAR.replace(year=2032), 2)])
    await pg_session.flush()
    assert await _partition_of(pg_session, org.id) == {"ai_activity_events_default"}
    conn = await pg_session.connection()
    assert await ensure_event_partition(conn, FAR.date().replace(day=1))
    assert await ensure_event_partition(conn, FAR.date().replace(day=1, month=6))
    assert await _partition_of(pg_session, org.id) == {
        "ai_activity_events_default",
        "ai_activity_events_p203105",
    }
    # Only partitions that ended before the cutoff go.
    while await drop_event_partition(conn, cutoff=FAR):
        pass
    assert "ai_activity_events_p203105" in await _partition_of(pg_session, org.id)
    end = datetime(2031, 6, 1, tzinfo=UTC)
    assert await drop_event_partition(conn, cutoff=end) == "ai_activity_events_p203105"
    assert await drop_event_partition(conn, cutoff=end) is None
    assert await _partition_of(pg_session, org.id) == {"ai_activity_events_default"}


@pytest.mark.isolation
async def test_every_partition_is_tenant_scoped(rls_probe_session: RlsProbe) -> None:
    session = rls_probe_session.session
    mine, _ = await make_org(session)
    theirs, _ = await make_org(session)
    now = datetime.now(UTC)
    for org in (mine, theirs):
        session.add_all([_event(org.id, now), _event(org.id, FAR, 2)])
    await session.flush()
    await ensure_event_partition(await session.connection(), FAR.date().replace(day=1))
    session.add(_event(theirs.id, FAR.replace(year=2033), 3))
    await session.flush()
    await session.execute(
        text(
            "GRANT SELECT ON ai_activity_events_p203105, ai_activity_events_default "
            "TO rudix_rls_probe"
        )
    )
    await rls_probe_session.become_probe(organization_id=mine.id, mode="strict")
    for table in (
        "ai_activity_events",
        f"ai_activity_events_p{now:%Y%m}",
        "ai_activity_events_p203105",
        "ai_activity_events_default",
    ):
        owners = await session.execute(text(f"SELECT organization_id FROM {table}"))
        assert set(owners.scalars().all()) <= {mine.id}, table
    with pytest.raises(DBAPIError, match="row-level security"):
        async with session.begin_nested():
            session.add(_event(theirs.id, now, 9))


async def test_only_the_maintenance_role_may_change_partitions(
    rls_probe_session: RlsProbe,
) -> None:
    await rls_probe_session.become_probe(organization_id=uuid4(), mode="strict")
    for call in (
        "ai_activity_ensure_partition(DATE '2031-01-01')",
        "ai_activity_drop_partition(now())",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with rls_probe_session.session.begin_nested():
                await rls_probe_session.session.execute(text(f"SELECT {call}"))


async def test_concurrent_workers_store_every_event_once(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        org, _ = await make_org(session)
        org_id = org.id
        for index in range(30):
            await enqueue_events(session, org_id, [activity(f"c:{index}")])
        await session.commit()

    async def worker() -> int:
        try:
            return await ingest.ingest_batch(org_id, session_factory=pg_session_factory)
        except ingest.OrganizationBusyError:
            return 0

    try:
        taken = await asyncio.gather(*(worker() for _ in range(5)))
        assert sum(taken) == 30
        async with pg_session_factory() as session:
            stored = await stored_events(session, org_id)
        assert [event.sequence for event in stored] == list(range(1, 31))
        assert len({event.idempotency_key for event in stored}) == 30
    finally:
        async with pg_session_factory() as session:
            await session.execute(delete(Organization).where(Organization.id == org_id))
            # No foreign key, so nothing cascades to the events.
            events = delete(AiActivityEvent).where(AiActivityEvent.organization_id == org_id)
            await session.execute(events)
            await session.commit()


async def test_a_locked_older_row_is_waited_for_and_not_jumped_over(
    pg_session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Order is what the windows are built on: the engine must never store a later event
    before an earlier one because another session holds the earlier row."""
    monkeypatch.setattr(settings, "ai_security_ingest_batch_size", 2)
    async with pg_session_factory() as session:
        org, _ = await make_org(session)
        org_id = org.id
        for index in range(4):
            await enqueue_events(session, org_id, [activity(f"o:{index}")])
        await session.commit()
    try:
        async with pg_session_factory() as other:
            oldest = (
                select(OutboxMessage.id)
                .where(OutboxMessage.organization_id == org_id)
                .order_by(OutboxMessage.available_at)
                .limit(1)
                .with_for_update()
            )
            await other.execute(oldest)
            waiting = asyncio.create_task(
                ingest.ingest_batch(org_id, session_factory=pg_session_factory)
            )
            await asyncio.sleep(0.3)
            assert not waiting.done()
            await other.rollback()
        assert await waiting == 2
        assert await ingest.ingest_batch(org_id, session_factory=pg_session_factory) == 2
        async with pg_session_factory() as session:
            stored = await stored_events(session, org_id)
        assert [event.idempotency_key for event in stored] == ["o:0", "o:1", "o:2", "o:3"]
    finally:
        async with pg_session_factory() as session:
            await session.execute(delete(Organization).where(Organization.id == org_id))
            events = delete(AiActivityEvent).where(AiActivityEvent.organization_id == org_id)
            await session.execute(events)
            await session.commit()


async def test_a_worker_killed_before_commit_leaves_the_batch(
    pg_session_factory: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with pg_session_factory() as session:
        org, _ = await make_org(session)
        org_id = org.id
        await enqueue_events(session, org_id, [activity("k:1")])
        await session.commit()

    async def killed(*_: Any, **__: Any) -> None:
        raise asyncio.CancelledError

    try:
        with monkeypatch.context() as patch:
            patch.setattr(type(ingest._repository), "delete_rows", killed)
            with pytest.raises(asyncio.CancelledError):
                await ingest.ingest_batch(org_id, session_factory=pg_session_factory)
        async with pg_session_factory() as session:
            assert (
                await session.execute(
                    select(AiActivityEvent.id).where(AiActivityEvent.organization_id == org_id)
                )
            ).all() == []
        assert await ingest.ingest_batch(org_id, session_factory=pg_session_factory) == 1
        async with pg_session_factory() as session:
            assert [e.sequence for e in await stored_events(session, org_id)] == [1]
    finally:
        async with pg_session_factory() as session:
            await session.execute(delete(Organization).where(Organization.id == org_id))
            # No foreign key, so nothing cascades to the events.
            events = delete(AiActivityEvent).where(AiActivityEvent.organization_id == org_id)
            await session.execute(events)
            await session.commit()
