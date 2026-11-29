"""``app.db.partitioning`` against a stateful fake PostgreSQL connection (no database)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core import maintenance_metrics
from app.db import partitioning as part

NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)
TABLE = "usage_events"


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def all(self) -> list[Any]:
        return self._rows


class FakePgConn:
    def __init__(self, *, partitioned: bool, partitions: list[str]) -> None:
        self.dialect = SimpleNamespace(name="postgresql")
        self.partitioned = partitioned
        self.partitions = list(partitions)
        self.statements: list[str] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        if "pg_partitioned_table" in sql:
            assert params == {"table": TABLE}
            return _Result([(1,)] if self.partitioned else [])
        if "pg_inherits" in sql:
            return _Result([(name,) for name in sorted(self.partitions)])
        created = re.match(r'CREATE TABLE IF NOT EXISTS "(\w+)" PARTITION OF', sql)
        if created:
            self.partitions.append(created.group(1))
        dropped = re.match(r'DROP TABLE "(\w+)"', sql)
        if dropped:
            self.partitions.remove(dropped.group(1))
        return _Result([])


def _conn(**kwargs: Any) -> Any:
    return cast(Any, FakePgConn(**kwargs))


@pytest.fixture
def gauge(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool]]:
    samples: list[tuple[str, bool]] = []
    monkeypatch.setattr(part, "set_partition_missing", lambda t, m: samples.append((t, m)))
    assert maintenance_metrics.set_partition_missing is not None
    return samples


def test_detach_and_drop_sql_quote_identifiers() -> None:
    assert part.detach_partition_sql(TABLE, "usage_events_p202601") == (
        'ALTER TABLE "usage_events" DETACH PARTITION "usage_events_p202601"'
    )
    assert part.drop_table_sql("usage_events_p202601") == 'DROP TABLE "usage_events_p202601"'
    with pytest.raises(ValueError, match="invalid SQL identifier"):
        part.drop_table_sql("x; DROP")


async def test_is_partitioned_and_list_partitions_query_postgres() -> None:
    assert await part.is_partitioned(_conn(partitioned=True, partitions=[]), TABLE) is True
    conn = _conn(partitioned=False, partitions=["usage_events_p202610", "usage_events_default"])
    assert await part.is_partitioned(conn, TABLE) is False
    assert await part.list_partitions(conn, TABLE) == [
        "usage_events_default",
        "usage_events_p202610",
    ]
    assert await part.partition_missing(conn, TABLE, date(2026, 10, 1)) is False
    assert await part.partition_missing(conn, TABLE, date(2026, 12, 1)) is True


async def test_ensure_future_partitions_creates_missing_months(
    gauge: list[tuple[str, bool]],
) -> None:
    conn = _conn(partitioned=True, partitions=["usage_events_p202611"])
    result = await part.ensure_future_partitions(conn, TABLE, now=NOW, months_ahead=2)
    assert result.partitioned is True
    assert result.created == ("usage_events_p202612", "usage_events_p202701")
    assert result.next_month_missing is False
    assert gauge == [(TABLE, False)]
    assert sum(s.startswith("SET LOCAL lock_timeout") for s in conn.statements) == 2

    # A second run is idempotent: nothing left to create.
    again = await part.ensure_future_partitions(conn, TABLE, now=NOW, months_ahead=2)
    assert again.created == ()


async def test_ensure_future_partitions_skips_unpartitioned_tables(
    gauge: list[tuple[str, bool]],
) -> None:
    conn = _conn(partitioned=False, partitions=[])
    result = await part.ensure_future_partitions(conn, TABLE, now=NOW)
    assert result == part.EnsureResult(table=TABLE, partitioned=False)
    assert gauge == [] and not any("CREATE TABLE" in s for s in conn.statements)


async def test_report_missing_partition_sets_gauge_without_creating(
    gauge: list[tuple[str, bool]],
) -> None:
    conn = _conn(partitioned=True, partitions=["usage_events_p202611"])
    assert await part.report_missing_partition(conn, TABLE, now=NOW) is True
    assert gauge == [(TABLE, True)]
    assert not any("CREATE TABLE" in s for s in conn.statements)

    conn = _conn(partitioned=True, partitions=["usage_events_p202612"])
    assert await part.report_missing_partition(conn, TABLE, now=NOW) is False
    assert gauge[-1] == (TABLE, False)


async def test_drop_expired_partitions_detaches_and_drops_only_old_months() -> None:
    conn = _conn(
        partitioned=True,
        partitions=[
            "usage_events_p202508",
            "usage_events_p202509",
            "usage_events_p202610",
            "usage_events_default",
            "usage_events_p202613",
        ],
    )
    # 2025-09 ends exactly at the cutoff, so it goes; 2026-10 ends after it and stays.
    dropped = await part.drop_expired_partitions(
        conn, TABLE, cutoff=datetime(2025, 10, 1, tzinfo=UTC)
    )
    assert dropped == ["usage_events_p202508", "usage_events_p202509"]
    assert any('DETACH PARTITION "usage_events_p202509"' in s for s in conn.statements)
    assert "usage_events_p202610" in conn.partitions
    assert "usage_events_default" in conn.partitions

    # Naive cutoffs are read as UTC; an unpartitioned table is left alone.
    assert await part.drop_expired_partitions(conn, TABLE, cutoff=datetime(2025, 10, 1)) == []
    plain = _conn(partitioned=False, partitions=["usage_events_p202508"])
    assert await part.drop_expired_partitions(plain, TABLE, cutoff=NOW) == []
    assert plain.partitions == ["usage_events_p202508"]
