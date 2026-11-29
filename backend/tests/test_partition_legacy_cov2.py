"""Scripted-connection coverage of ``app.db.partition_legacy`` (no PostgreSQL needed).

The real SQL is exercised by ``test_partition_legacy_pg.py``; here a fake connection answers
each statement by a keyword so the control flow of every check and of the drop is asserted.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from app.core.config import settings
from app.db import partition_legacy as pl

NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)
TABLE = "events"
LEGACY = "events_legacy_202609"

Responder = Callable[[str, dict[str, Any]], Any]


class _Result:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar(self) -> Any:
        return self._value

    def __iter__(self) -> Any:
        return iter(self._value)


class FakeConn:
    def __init__(self, responder: Responder) -> None:
        self.responder = responder
        self.statements: list[str] = []
        self.rolled_back = False

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        return _Result(self.responder(sql, params or {}))

    async def rollback(self) -> None:
        self.rolled_back = True


def _conn(responder: Responder) -> Any:
    return FakeConn(responder)


async def test_helpers_run_their_sql() -> None:
    def responder(sql: str, params: dict[str, Any]) -> Any:
        if "pg_attribute" in sql:
            return [("id",), ("created_at",)]
        if "to_char" in sql:
            return [("2026-09",), ("2026-10",)]
        return 7

    conn = _conn(responder)
    assert await pl._scalar(conn, "SELECT 1") == 7
    assert await pl._columns(conn, TABLE) == {"id", "created_at"}
    assert await pl._write_counter(conn, TABLE) == 7
    marker = NOW
    assert await pl._changed_months(conn, TABLE, marker, True) == {"2026-09", "2026-10"}
    assert "updated_at > :m" in conn.statements[-1]
    assert await pl._changed_months(conn, TABLE, marker, False) == {"2026-09", "2026-10"}
    assert "updated_at" not in conn.statements[-1]
    assert any("pg_stat_clear_snapshot" in s for s in conn.statements)


async def test_write_counter_defaults_to_zero_and_dependency_counts() -> None:
    assert await pl._write_counter(_conn(lambda sql, p: None), TABLE) == 0

    def responder(sql: str, params: dict[str, Any]) -> Any:
        if "contype = 'f'" in sql:
            return 2
        if "pg_rewrite" in sql:
            return None
        return 4

    assert await pl._dependency_counts(_conn(responder), LEGACY) == (2, 0, 4)


def _freshness_responder(
    *, newest_new: Any, newest_old: Any, missing: Any, later: Any
) -> Responder:
    def responder(sql: str, params: dict[str, Any]) -> Any:
        if "max(created_at) FROM" in sql and f'"{TABLE}"' in sql and "_legacy_" not in sql:
            return newest_new
        if "max(created_at) FROM" in sql:
            return newest_old
        if "NOT EXISTS" in sql:
            assert ("cutoff" in params) == ("l.created_at >= :cutoff" in sql)
            return missing
        return later

    return responder


async def test_freshness_passes_and_reports_detail() -> None:
    conn = _conn(
        _freshness_responder(
            newest_new=datetime(2026, 10, 1), newest_old=datetime(2026, 9, 1), missing=0, later=0
        )
    )
    passed, detail = await pl._freshness(conn, TABLE, LEGACY, cutoff=None, has_updated=True)
    assert passed is True
    assert "newest is newer: yes" in detail
    assert "legacy rows missing from the replacement: 0" in detail


async def test_freshness_fails_on_missing_later_and_stale_replacement() -> None:
    conn = _conn(
        _freshness_responder(
            newest_new=datetime(2026, 8, 1), newest_old=datetime(2026, 9, 1), missing=3, later=2
        )
    )
    passed, detail = await pl._freshness(conn, TABLE, LEGACY, cutoff=NOW, has_updated=True)
    assert passed is False
    assert "newer: no" in detail
    assert "missing from the replacement: 3" in detail
    assert "updated after their copy: 2" in detail

    # An empty legacy table counts as "replacement is newer"; no updated_at skips the join.
    conn = _conn(_freshness_responder(newest_new=None, newest_old=None, missing=None, later=99))
    passed, detail = await pl._freshness(conn, TABLE, LEGACY, cutoff=None, has_updated=False)
    assert passed is True
    assert not any("l.updated_at > r.updated_at" in s for s in conn.statements)


async def test_load_retention_cutoff(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.admin.repositories.retention import RetentionRepository

    conn = cast(Any, object())
    assert await pl.load_retention_cutoff(conn, "not_a_retained_table", now=NOW) is None

    class _Session:
        def __init__(self, bind: Any) -> None:
            self.bind = bind

    monkeypatch.setattr(pl, "AsyncSession", _Session)

    async def overrides(self: Any, session: Any) -> dict[str, int]:
        assert isinstance(session, _Session) and session.bind is conn
        return {"org": 10}

    monkeypatch.setattr(RetentionRepository, "audit_retention_overrides", overrides)
    monkeypatch.setattr(settings, "retention_enabled", True)
    monkeypatch.setattr(settings, "retention_audit_logs_days", 30)
    monkeypatch.setattr(settings, "retention_usage_events_days", 90)

    audit = await pl.load_retention_cutoff(conn, "audit_logs", now=NOW)
    assert audit == NOW - pl.timedelta(days=10)
    usage = await pl.load_retention_cutoff(conn, "usage_events", now=NOW)
    assert usage == NOW - pl.timedelta(days=90)

    monkeypatch.setattr(settings, "retention_enabled", False)
    assert await pl.load_retention_cutoff(conn, "audit_logs", now=NOW) is None


def _run_checks_responder(
    *,
    exists: bool = True,
    changed_months: list[str] | None = None,
    write_counters: tuple[int, int] = (5, 5),
    deps: tuple[int, int, int] = (0, 0, 0),
    freshness_ok: bool = True,
    has_updated: bool = True,
) -> Responder:
    counters = itertools.cycle(write_counters)

    def responder(sql: str, params: dict[str, Any]) -> Any:
        if "to_regclass" in sql:
            return exists
        if "pg_attribute" in sql:
            return [("id",), ("created_at",)] + ([("updated_at",)] if has_updated else [])
        if "to_char" in sql:
            return [(m,) for m in (changed_months or [])]
        if "pg_stat_clear_snapshot" in sql:
            return None
        if "n_tup_ins" in sql:
            return next(counters)
        if "contype = 'f'" in sql:
            return deps[0]
        if "pg_rewrite" in sql:
            return deps[1]
        if "pg_attrdef" in sql:
            return deps[2]
        if "NOT EXISTS" in sql:
            return 0 if freshness_ok else 4
        if "l.updated_at > r.updated_at" in sql:
            return 0
        if "max(created_at) FROM" in sql and "_legacy_" not in sql:
            return datetime(2026, 10, 1)
        if "max(created_at) FROM" in sql:
            return datetime(2026, 9, 1)
        if "max(" in sql:
            return datetime(2026, 9, 1)
        return None

    return responder


@pytest.fixture
def stub_partition_calls(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"partitioned": {TABLE: True, LEGACY: False}}

    async def is_partitioned(conn: Any, name: str) -> bool:
        return bool(state["partitioned"].get(name, False))

    async def month_checksums(conn: Any, name: str) -> dict[str, tuple[int, str]]:
        return {"2026-09": (3, "abc")}

    async def no_cutoff(conn: Any, table: str, *, now: datetime) -> None:
        return None

    monkeypatch.setattr(pl, "is_partitioned", is_partitioned)
    monkeypatch.setattr(pl, "month_checksums", month_checksums)
    monkeypatch.setattr(pl, "load_retention_cutoff", no_cutoff)
    return state


async def test_run_checks_all_pass(stub_partition_calls: dict[str, Any]) -> None:
    conn = _conn(_run_checks_responder())
    report = await pl.run_checks(conn, TABLE, LEGACY, now=NOW, stat_interval_seconds=0)
    assert [c.name for c in report.checks] == [
        "name",
        "partitioned",
        "age",
        "month_counts",
        "checksums",
        "freshness",
        "legacy_idle",
        "dependencies",
    ]
    assert report.ok, [c for c in report.checks if not c.passed]
    assert any("max(greatest(created_at, updated_at))" in s for s in conn.statements)


async def test_run_checks_sleeps_between_counters(
    stub_partition_calls: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    slept: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(pl.asyncio, "sleep", fake_sleep)
    report = await pl.run_checks(
        _conn(_run_checks_responder(write_counters=(1, 4), has_updated=False)),
        TABLE,
        LEGACY,
        now=NOW,
        stat_interval_seconds=2.5,
    )
    assert slept == [2.5]
    idle = next(c for c in report.checks if c.name == "legacy_idle")
    assert idle.passed is False
    assert "writes counted during 2.5s: 3" in idle.detail
    assert not report.ok


async def test_run_checks_stops_on_name_and_partitioned_failures(
    stub_partition_calls: dict[str, Any],
) -> None:
    missing = await pl.run_checks(
        _conn(_run_checks_responder(exists=False)), TABLE, LEGACY, now=NOW
    )
    assert [c.name for c in missing.checks] == ["name"]
    assert "exists: no" in missing.checks[0].detail

    stub_partition_calls["partitioned"][TABLE] = False
    plain_replacement = await pl.run_checks(_conn(_run_checks_responder()), TABLE, LEGACY, now=NOW)
    assert [c.name for c in plain_replacement.checks] == ["name", "partitioned"]
    assert plain_replacement.checks[1].passed is False
    assert "partitioned: no" in plain_replacement.checks[1].detail


async def test_run_checks_reports_dependencies_and_changed_months(
    stub_partition_calls: dict[str, Any],
) -> None:
    report = await pl.run_checks(
        _conn(
            _run_checks_responder(changed_months=["2026-09"], deps=(1, 0, 2), freshness_ok=False)
        ),
        TABLE,
        LEGACY,
        now=NOW,
        stat_interval_seconds=0,
    )
    by_name = {c.name: c for c in report.checks}
    assert "not compared (changed since the swap): 2026-09" in by_name["checksums"].detail
    assert by_name["dependencies"].passed is False
    assert "foreign keys: 1; views: 0; column defaults of other tables: 2" in (
        by_name["dependencies"].detail
    )
    assert by_name["freshness"].passed is False


class FakeEngine:
    """connect() serves the dry run, begin() the locked drop."""

    def __init__(self, dry: FakeConn, locked: FakeConn | None = None) -> None:
        self.dry = dry
        self.locked = locked
        self.begins = 0

    def connect(self) -> Any:
        @asynccontextmanager
        async def ctx() -> Any:
            yield self.dry

        return ctx()

    def begin(self) -> Any:
        self.begins += 1
        locked = self.locked
        assert locked is not None

        @asynccontextmanager
        async def ctx() -> Any:
            yield locked

        return ctx()


async def test_drop_legacy_dry_run_and_wrong_confirmation(
    stub_partition_calls: dict[str, Any],
) -> None:
    dry = FakeConn(_run_checks_responder())
    engine = FakeEngine(dry)
    report = await pl.drop_legacy(
        cast(Any, engine), TABLE, LEGACY, confirm=None, now=NOW, stat_interval_seconds=0
    )
    assert report.ok and not report.dropped
    assert dry.rolled_back and engine.begins == 0

    report = await pl.drop_legacy(
        cast(Any, engine), TABLE, LEGACY, confirm="other", now=NOW, stat_interval_seconds=0
    )
    assert not report.dropped and engine.begins == 0


async def test_drop_legacy_does_not_drop_when_checks_fail(
    stub_partition_calls: dict[str, Any],
) -> None:
    dry = FakeConn(_run_checks_responder(deps=(1, 0, 0)))
    engine = FakeEngine(dry)
    report = await pl.drop_legacy(
        cast(Any, engine), TABLE, LEGACY, confirm=LEGACY, now=NOW, stat_interval_seconds=0
    )
    assert not report.ok and not report.dropped and engine.begins == 0


async def test_drop_legacy_drops_under_lock(stub_partition_calls: dict[str, Any]) -> None:
    locked = FakeConn(_run_checks_responder())
    engine = FakeEngine(FakeConn(_run_checks_responder()), locked)
    report = await pl.drop_legacy(
        cast(Any, engine), TABLE, LEGACY, confirm=LEGACY, now=NOW, stat_interval_seconds=0
    )
    assert report.dropped is True and report.ok
    assert any("ACCESS EXCLUSIVE" in s for s in locked.statements)
    assert locked.statements[-1].startswith("DROP TABLE") and "RESTRICT" in locked.statements[-1]


async def test_drop_legacy_refused_when_checks_fail_under_lock(
    stub_partition_calls: dict[str, Any],
) -> None:
    locked = FakeConn(_run_checks_responder(deps=(0, 1, 0)))
    engine = FakeEngine(FakeConn(_run_checks_responder()), locked)
    report = await pl.drop_legacy(
        cast(Any, engine), TABLE, LEGACY, confirm=LEGACY, now=NOW, stat_interval_seconds=0
    )
    assert report.dropped is False and not report.ok
    assert not any(s.startswith("DROP TABLE") for s in locked.statements)
