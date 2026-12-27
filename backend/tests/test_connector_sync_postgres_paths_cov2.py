"""Coverage round 2: PostgreSQL-only branches of the connector sync lease and poll queries.

SQLite cannot run advisory locks or ``FOR UPDATE SKIP LOCKED``; these tests drive the same
code with a recording session that reports the ``postgresql`` dialect and assert the
statements that would be sent.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.core.config import settings
from app.domains.connectors.services.sync import lease, schedule

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class _RecordingSession:
    def __init__(self, dialect: str, *, count: int = 0, rows: list[Any] | None = None) -> None:
        self._dialect = dialect
        self._count = count
        self._rows = rows or []
        self.statements: list[Any] = []
        self.params: list[Any] = []

    def get_bind(self) -> Any:
        return SimpleNamespace(dialect=SimpleNamespace(name=self._dialect))

    async def execute(self, statement: Any, params: Any = None) -> Any:
        self.statements.append(statement)
        self.params.append(params)
        return SimpleNamespace(
            scalar_one=lambda: self._count,
            all=lambda: self._rows,
        )


def test_lock_key_is_stable_signed_64_bit_and_scoped_by_kind() -> None:
    value = uuid4()
    key = lease._lock_key("org", value)
    assert key == lease._lock_key("org", value)
    assert key != lease._lock_key("connection", value)
    assert -(2**63) <= key < 2**63


async def test_over_cap_takes_advisory_locks_on_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "connector_sync_max_concurrent_per_org", 2)
    monkeypatch.setattr(settings, "connector_sync_max_concurrent_per_connection", 1)
    run = SimpleNamespace(id=uuid4(), organization_id=uuid4(), connection_id=uuid4())
    session = _RecordingSession("postgresql", count=0)
    assert await lease.over_cap(session, run, NOW) is None  # type: ignore[arg-type]
    locks = [p for p in session.params if p is not None]
    assert [p["key"] for p in locks] == [
        lease._lock_key("org", run.organization_id),
        lease._lock_key("connection", run.connection_id),
    ]
    assert "pg_advisory_xact_lock" in str(session.statements[0])


async def test_over_cap_reports_the_cap_that_is_reached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "connector_sync_max_concurrent_per_org", 2)
    monkeypatch.setattr(settings, "connector_sync_max_concurrent_per_connection", 0)
    run = SimpleNamespace(id=uuid4(), organization_id=uuid4(), connection_id=uuid4())
    sqlite = _RecordingSession("sqlite", count=2)
    assert await lease.over_cap(sqlite, run, NOW) == "org_cap"  # type: ignore[arg-type]
    assert [p for p in sqlite.params if p is not None] == []  # no advisory lock off PostgreSQL
    monkeypatch.setattr(settings, "connector_sync_max_concurrent_per_org", 0)
    idle = _RecordingSession("sqlite", count=99)
    assert await lease.over_cap(idle, run, NOW) is None  # type: ignore[arg-type]
    assert idle.statements == []


async def test_reaper_locks_candidate_rows_with_skip_locked_on_postgres() -> None:
    session = _RecordingSession("postgresql", rows=[])
    assert await lease.reap_stale_runs(session, now=NOW, limit=5) == []  # type: ignore[arg-type]
    sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE OF connector_sync_runs SKIP LOCKED" in sql
    assert len(session.statements) == 1  # nothing to release

    plain = _RecordingSession("sqlite", rows=[])
    await lease.reap_stale_runs(plain, now=NOW, limit=5)  # type: ignore[arg-type]
    assert "FOR UPDATE" not in str(plain.statements[0].compile(dialect=postgresql.dialect()))


def test_due_jobs_statement_locks_only_job_rows_on_postgres() -> None:
    locked = schedule.due_jobs_statement(NOW, limit=10, postgres=True)
    sql = str(locked.compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE OF connector_sync_jobs SKIP LOCKED" in sql
    unlocked = schedule.due_jobs_statement(NOW, limit=10, postgres=False)
    assert "FOR UPDATE" not in str(unlocked.compile(dialect=postgresql.dialect()))
