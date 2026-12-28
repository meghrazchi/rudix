"""PostgreSQL behaviour behind the first review of AI Protect (1.9.0, R19-01 to R19-04)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.application.ai_security import dispatch, gate, issue_sink, retention
from app.application.ai_security.emit import enqueue_events
from app.application.ai_security.ingest import ingest_batch
from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState
from app.models.ai_security import AiSecurityIssue
from app.models.organization import Organization
from tests.ai_security_support import activity, make_collection, make_document, make_label, make_org

pytestmark = pytest.mark.requires_postgres

Factory = async_sessionmaker[AsyncSession]
STRONG_LOCKS = text(
    "SELECT c.relname, l.mode FROM pg_locks l JOIN pg_class c ON c.oid = l.relation "
    "WHERE l.pid = pg_backend_pid() AND l.granted AND c.relname = 'organizations' "
    "AND l.mode NOT IN ('AccessShareLock', 'RowShareLock')"
)


@pytest.fixture(autouse=True)
def _fresh_gate() -> Iterator[None]:
    gate.forget_all()
    yield
    gate.forget_all()


class Org:
    def __init__(self, factory: Factory) -> None:
        self.factory = factory

    async def build(self) -> Org:
        async with self.factory() as session:
            org, user = await make_org(session)
            self.id, self.user_id = org.id, user.id
            self.documents: list[UUID] = []
            for value in ("acme", "globex"):
                document = await make_document(session, org, user)
                collection = await make_collection(session, org, user, [document])
                await make_label(session, org, value, collections=[collection])
                self.documents.append(document.id)
            await session.commit()
        return self

    async def act(self, *events: dict[str, Any]) -> None:
        async with self.factory() as session:
            for values in events:
                fields = {"actor_user_id": self.user_id, **values}
                await enqueue_events(session, self.id, [activity(**fields)])
            await session.commit()

    async def process(self) -> list[AiSecurityIssue]:
        while await dispatch.process_organization(self.id, session_factory=self.factory):
            pass
        async with self.factory() as session:
            stmt = select(AiSecurityIssue).where(AiSecurityIssue.organization_id == self.id)
            return list((await session.execute(stmt)).scalars().all())


@pytest.fixture
async def org(pg_session_factory: Factory) -> AsyncIterator[Org]:
    made = await Org(pg_session_factory).build()
    yield made
    async with pg_session_factory() as session:
        await session.execute(delete(Organization).where(Organization.id == made.id))
        await session.execute(
            delete(AiActivityEvent).where(AiActivityEvent.organization_id == made.id)
        )
        await session.commit()


async def _delete_user(factory: Factory, user_id: UUID) -> None:
    async with factory() as session:
        await session.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
        await session.commit()


DELETES = [{"kind": "tool_delete", "tool_name": "documents.delete"}] * 21


async def test_a_deleted_account_neither_hides_nor_stops_anything(
    org: Org, pg_session_factory: Factory
) -> None:
    await org.act(*DELETES)
    async with pg_session_factory() as session:
        await session.execute(
            text("DELETE FROM documents WHERE organization_id = :o"), {"o": org.id}
        )
        await session.commit()
    # Stored, then the account goes, then the evaluation runs.
    assert await ingest_batch(org.id, session_factory=pg_session_factory) == 21
    await _delete_user(pg_session_factory, org.user_id)
    (issue,) = await org.process()
    assert issue.detector == "mass_destructive_writes" and issue.actor_user_id is None
    assert issue.correlation_key == f"actor:{org.user_id}" and issue.event_count == 21
    # The engine goes on.
    await org.act({"actor_user_id": None})
    await org.process()
    async with pg_session_factory() as session:
        state = await session.get(AiSecurityEngineState, org.id)
        assert state is not None and state.processed_sequence == state.last_sequence == 22


async def test_an_account_deleted_during_the_evaluation_waits_for_it(
    org: Org, pg_session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The row lock closes the gap between looking the account up and writing the issue."""
    await org.act(*DELETES)
    looked_up = asyncio.Event()
    original = issue_sink._repository.existing_user

    async def slow(session: AsyncSession, user_id: UUID | None) -> UUID | None:
        found = await original(session, user_id)
        looked_up.set()
        await asyncio.sleep(0.5)
        return found

    monkeypatch.setattr(issue_sink._repository, "existing_user", slow)
    async with pg_session_factory() as session:
        await session.execute(
            text("DELETE FROM documents WHERE organization_id = :o"), {"o": org.id}
        )
        await session.commit()
    work = asyncio.create_task(org.process())
    await looked_up.wait()
    await _delete_user(pg_session_factory, org.user_id)
    (issue,) = await work
    assert issue.correlation_key == f"actor:{org.user_id}"


@pytest.mark.parametrize("place", ["before", "after"])
async def test_reads_do_not_hide_a_sending(org: Org, place: str) -> None:
    run = {"agent_run_id": uuid4()}
    acme, globex = org.documents
    reads = [{"kind": "tool_read", "documents": [globex], **run}] * 520
    send = {
        "kind": "tool_write",
        "tool_name": "external_mcp.x.post",
        "destination_type": "mcp_server",
        "destination_id": "x",
        "audience_kind": "external",
        **run,
    }
    first = {"kind": "tool_read", "documents": [acme], **run}
    if place == "before":
        await org.act(first, *reads, send)
    else:
        await org.act(first, reads[0], send, *reads)
    issues = await org.process()
    assert [issue.detector for issue in issues] == ["cross_scope_exposure"]


async def test_reads_between_deletes_do_not_hide_them(org: Org) -> None:
    read = {"kind": "tool_read", "tool_name": "documents.get"}
    await org.act(*[item for one in DELETES for item in (*[read] * 25, one)])
    issues = await org.process()
    assert [issue.detector for issue in issues] == ["mass_destructive_writes"]
    assert issues[0].event_count == 21


# --- partitions ---------------------------------------------------------------------------


async def _partitions(factory: Factory) -> set[str]:
    async with factory() as session:
        rows = await session.execute(
            text(
                "SELECT inhrelid::regclass::text FROM pg_inherits "
                "WHERE inhparent = 'ai_activity_events'::regclass"
            )
        )
        return set(rows.scalars().all())


async def test_partition_changes_never_lock_organizations(pg_session_factory: Factory) -> None:
    async with pg_session_factory() as session:
        await session.execute(text("SELECT ai_activity_ensure_partition(DATE '2020-01-01')"))
        assert (await session.execute(STRONG_LOCKS)).all() == []
        await session.commit()
    async with pg_session_factory() as reader, pg_session_factory() as session:
        # An open transaction on organizations used to block the drop, and every later query.
        await reader.execute(select(func.count()).select_from(Organization))
        started = time.monotonic()
        dropped = await session.scalar(
            text("SELECT ai_activity_drop_partition('2020-02-01'::timestamptz)")
        )
        assert dropped == "ai_activity_events_p202001"
        assert (await session.execute(STRONG_LOCKS)).all() == []
        assert time.monotonic() - started < 2
        await session.commit()


async def test_a_blocked_drop_is_retried_and_does_not_stop_retention(
    org: Org, pg_session_factory: Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(retention, "_LOCK_RETRY_SECONDS", 0.1)
    async with pg_session_factory() as session:
        for month in ("2020-01-01", "2020-02-01"):
            await session.execute(text(f"SELECT ai_activity_ensure_partition(DATE '{month}')"))
        await session.commit()
    async with pg_session_factory() as session:
        session.add(AiSecurityEngineState(organization_id=org.id))
        gone = uuid4()
        for sequence, (owner, at) in enumerate(
            [(org.id, datetime(2020, 2, 3, tzinfo=UTC)), (gone, datetime.now(UTC))], start=1
        ):
            session.add(
                AiActivityEvent(
                    organization_id=owner,
                    occurred_at=at,
                    sequence=sequence,
                    idempotency_key=f"r:{sequence}",
                    surface="web",
                    kind="prompt",
                )
            )
            await session.flush()
        await session.commit()
    async with pg_session_factory() as reader:
        await reader.execute(text("SELECT count(*) FROM ai_activity_events"))
        blocked = await retention.purge_expired(session_factory=pg_session_factory)
        await reader.rollback()
    # The rows of the old partition and of the organization that is gone went anyway.
    assert blocked["events"] >= 2 and blocked["partitions_dropped"] == 0
    async with pg_session_factory() as session:
        left = select(func.count()).select_from(AiActivityEvent)
        owners = AiActivityEvent.organization_id.in_([org.id, gone])
        assert await session.scalar(left.where(owners)) == 0
    assert "ai_activity_events_p202001" in await _partitions(pg_session_factory)
    result = await retention.purge_expired(session_factory=pg_session_factory)
    assert result["partitions_dropped"] >= 2
    assert not {"ai_activity_events_p202001", "ai_activity_events_p202002"} & await _partitions(
        pg_session_factory
    )
