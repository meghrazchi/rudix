"""R10-02: ``partition_table.py drop-legacy`` against a converted scratch table on PostgreSQL.

``rudix_legacy_probe`` is converted with the existing create-shadow, backfill and swap; the
swap is dated September 2026 so the legacy copy is ``rudix_legacy_probe_legacy_202609``.
No application table is converted or dropped.
"""

from __future__ import annotations

import importlib.util
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")

from app.core.config import settings
from app.db import partition_legacy as pl
from app.db import partition_migration as pm
from app.db.partitioning import is_partitioned, list_partitions

pytestmark = pytest.mark.requires_postgres

PROBE = "rudix_legacy_probe"
PLAIN = "rudix_legacy_plain"
SWAP_AT = datetime(2026, 9, 15, tzinfo=UTC)
LEGACY = pm.legacy_name(PROBE, SWAP_AT)
VIEW = "rudix_legacy_probe_view"
SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "partition_table.py"


async def _drop_all(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(f'DROP VIEW IF EXISTS "{VIEW}"'))
        for table in (
            PROBE,
            pm.shadow_name(PROBE),
            LEGACY,
            PLAIN,
            pm.legacy_name(PLAIN, SWAP_AT),
        ):
            await conn.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))


async def _insert(engine: AsyncEngine, table: str, created: list[datetime]) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                f"INSERT INTO {table} (id, event_type, created_at, updated_at) "
                "VALUES (:id, 'probe', :c, :c)"
            ),
            [{"id": uuid4(), "c": value} for value in created],
        )


async def _count(engine: AsyncEngine, table: str) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def _exists(engine: AsyncEngine, table: str) -> bool:
    async with engine.connect() as conn:
        found = await conn.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table})
        return bool(found.scalar_one())


@pytest_asyncio.fixture
async def converted(pg_engine: AsyncEngine) -> AsyncIterator[datetime]:
    """Converted probe with one post-swap row in the replacement; yields the clock."""
    await _drop_all(pg_engine)
    now = datetime.now(UTC)
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                f"CREATE TABLE {PROBE} (id uuid NOT NULL, event_type varchar(64) NOT NULL,"
                " created_at timestamptz NOT NULL DEFAULT now(),"
                " updated_at timestamptz NOT NULL DEFAULT now(),"
                f" CONSTRAINT pk_{PROBE} PRIMARY KEY (id))"
            )
        )
    await _insert(pg_engine, PROBE, [now - timedelta(days=d, minutes=d) for d in range(1, 91)])
    await pm.create_shadow(pg_engine, PROBE, now=now)
    assert (await pm.backfill(pg_engine, PROBE, batch_size=1000)).complete
    assert await pm.swap(pg_engine, PROBE, now=SWAP_AT) == LEGACY
    # The app writes on. One day back keeps the row in a month the legacy table also
    # holds (its rows are 1 to 90 days old): one minute back fell into a month of its own on
    # the first of a month, and only months present in both tables are reported.
    await _insert(pg_engine, PROBE, [now - timedelta(days=1)])
    try:
        yield now
    finally:
        await _drop_all(pg_engine)


def _checks(report: pl.LegacyDropReport) -> dict[str, bool]:
    return {check.name: check.passed for check in report.checks}


async def _run(
    engine: AsyncEngine, now: datetime, *, confirm: str | None = None, **kwargs: object
) -> pl.LegacyDropReport:
    options: dict[str, object] = {"stat_interval_seconds": 0, **kwargs}
    return await pl.drop_legacy(
        engine,
        PROBE,
        LEGACY,
        confirm=confirm,
        now=now,
        **options,  # type: ignore[arg-type]
    )


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("partition_table_legacy", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_dry_run_passes_every_check_and_drops_nothing(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    report = await _run(pg_engine, converted)
    assert report.ok and not report.dropped
    assert list(_checks(report)) == [
        "name",
        "partitioned",
        "age",
        "month_counts",
        "checksums",
        "freshness",
        "legacy_idle",
        "dependencies",
    ]
    # The month with the post-swap row is changed and not checksummed.
    checksums = next(c for c in report.checks if c.name == "checksums")
    post_swap_month = converted - timedelta(days=1)
    assert f"changed since the swap): {post_swap_month:%Y-%m}" in checksums.detail
    assert await _exists(pg_engine, LEGACY)
    assert report.sql[-1] == f'DROP TABLE "{LEGACY}" RESTRICT'

    # A second read interval also counts no writes.
    assert _checks(await _run(pg_engine, converted, stat_interval_seconds=0.05))["legacy_idle"]


@pytest.mark.asyncio
async def test_script_dry_run_and_confirmation(
    pg_migrated_url: str,
    pg_engine: AsyncEngine,
    converted: datetime,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    script = _load_script()
    monkeypatch.setattr(script, "_database_url", lambda: pg_migrated_url)
    base = ["drop-legacy", PROBE, "--legacy", LEGACY, "--stat-interval-seconds", "0"]

    async def _main(*extra: str) -> int:
        return int(await script._run(script._parse_args([*base, *extra])))

    assert await _main() == 0
    out = capsys.readouterr().out
    assert "check freshness: ok" in out and "DRY RUN: nothing dropped" in out
    assert "SET LOCAL lock_timeout = '5s'" in out and f'DROP TABLE "{LEGACY}"' in out

    for wrong in (f"{PROBE}_legacy_202608", LEGACY.upper()):
        with pytest.raises(SystemExit) as excinfo:
            script._parse_args([*base, "--confirm", wrong])
        assert excinfo.value.code == 2
    assert await _exists(pg_engine, LEGACY)

    assert await _main("--min-age-days", "100000", "--confirm", LEGACY) == 1
    out = capsys.readouterr().out
    assert "check age: FAILED" in out and "REFUSED" in out
    assert await _exists(pg_engine, LEGACY)

    assert await _main("--confirm", LEGACY) == 0
    assert f"dropped: {LEGACY}" in capsys.readouterr().out
    assert not await _exists(pg_engine, LEGACY)


@pytest.mark.asyncio
async def test_lock_timeout_drops_nothing_and_exits_one(
    pg_migrated_url: str,
    pg_engine: AsyncEngine,
    converted: datetime,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A reader holding the legacy table makes the drop give up after lock_timeout."""
    script = _load_script()
    monkeypatch.setattr(script, "_database_url", lambda: pg_migrated_url)
    argv = [
        "drop-legacy",
        PROBE,
        "--legacy",
        LEGACY,
        "--stat-interval-seconds",
        "0",
        "--lock-timeout",
        "200ms",
        "--confirm",
        LEGACY,
    ]
    async with pg_engine.connect() as holder:
        await holder.execute(text(f'LOCK TABLE "{LEGACY}" IN ACCESS SHARE MODE'))
        code = int(await script._run(script._parse_args(argv)))
        await holder.rollback()
    assert code == 1
    captured = capsys.readouterr()
    assert "55P03" in captured.err and "nothing was dropped" in captured.err
    assert "dropped:" not in captured.out
    assert await _exists(pg_engine, LEGACY)


@pytest.mark.asyncio
async def test_wrong_or_missing_confirmation_refuses(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    for confirm in (None, "", f"{PROBE}_legacy_202610", PROBE):
        report = await _run(pg_engine, converted, confirm=confirm)
        assert report.ok and not report.dropped
    assert await _exists(pg_engine, LEGACY)


@pytest.mark.asyncio
async def test_row_written_to_legacy_after_the_swap_fails_freshness(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    await _insert(pg_engine, LEGACY, [converted - timedelta(seconds=10)])
    report = await _run(pg_engine, converted, confirm=LEGACY)
    assert not report.ok and not report.dropped
    assert _checks(report)["freshness"] is False
    detail = next(c.detail for c in report.checks if c.name == "freshness")
    assert "missing from the replacement: 1" in detail
    assert await _exists(pg_engine, LEGACY)


@pytest.mark.asyncio
async def test_update_of_a_legacy_row_after_the_swap_fails_freshness(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                f"UPDATE {LEGACY} SET updated_at = now() "
                f"WHERE created_at = (SELECT min(created_at) FROM {LEGACY})"
            )
        )
    report = await _run(pg_engine, converted, confirm=LEGACY)
    assert _checks(report)["freshness"] is False and not report.dropped
    assert "updated after their copy: 1" in next(
        c.detail for c in report.checks if c.name == "freshness"
    )


@pytest.mark.asyncio
async def test_month_with_fewer_rows_in_the_replacement_fails(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(f"DELETE FROM {PROBE} WHERE created_at = (SELECT min(created_at) FROM {PROBE})")
        )
        oldest = (await conn.execute(text(f"SELECT min(created_at) FROM {LEGACY}"))).scalar_one()
    report = await _run(pg_engine, converted, confirm=LEGACY)
    assert _checks(report)["month_counts"] is False and not report.dropped
    detail = next(c.detail for c in report.checks if c.name == "month_counts")
    assert f"fewer rows in: {oldest.astimezone(UTC):%Y-%m}" in detail
    assert await _exists(pg_engine, LEGACY)


@pytest.mark.asyncio
async def test_changed_row_in_an_old_month_fails_the_checksum(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    # Same count, different content, and no newer timestamp: the month is "unchanged".
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                f"UPDATE {PROBE} SET event_type = 'edited' "
                f"WHERE created_at = (SELECT min(created_at) FROM {PROBE})"
            )
        )
    report = await _run(pg_engine, converted)
    assert _checks(report)["checksums"] is False


@pytest.mark.asyncio
async def test_success_drops_only_the_legacy_table(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    before = await _count(pg_engine, PROBE)
    async with pg_engine.connect() as conn:
        partitions = await list_partitions(conn, PROBE)
    report = await _run(pg_engine, converted, confirm=LEGACY)
    assert report.ok and report.dropped
    assert not await _exists(pg_engine, LEGACY)
    assert await _count(pg_engine, PROBE) == before
    async with pg_engine.connect() as conn:
        assert await is_partitioned(conn, PROBE)
        assert await list_partitions(conn, PROBE) == partitions

    # Rerun: the legacy table is gone, so the name check fails and nothing else happens.
    again = await _run(pg_engine, converted, confirm=LEGACY)
    assert not again.ok and _checks(again) == {"name": False}


@pytest.mark.asyncio
async def test_view_on_the_legacy_table_blocks_the_drop(
    pg_engine: AsyncEngine, converted: datetime
) -> None:
    async with pg_engine.begin() as conn:
        await conn.execute(text(f"CREATE VIEW {VIEW} AS SELECT id FROM {LEGACY}"))
    report = await _run(pg_engine, converted, confirm=LEGACY)
    assert _checks(report)["dependencies"] is False and not report.dropped
    assert "views: 1" in next(c.detail for c in report.checks if c.name == "dependencies")


@pytest.mark.asyncio
async def test_name_and_partitioned_checks(pg_engine: AsyncEngine, converted: datetime) -> None:
    async with pg_engine.connect() as conn:
        bad = await pl.run_checks(conn, PROBE, f"{PROBE}_old", now=converted)
        missing = await pl.run_checks(conn, PROBE, f"{PROBE}_legacy_202501", now=converted)
    assert _checks(bad) == {"name": False} and _checks(missing) == {"name": False}

    plain_legacy = pm.legacy_name(PLAIN, SWAP_AT)
    async with pg_engine.begin() as conn:
        for table in (PLAIN, plain_legacy):
            await conn.execute(text(f"CREATE TABLE {table} (id uuid, created_at timestamptz)"))
    async with pg_engine.connect() as conn:
        report = await pl.run_checks(conn, PLAIN, plain_legacy, now=converted)
        on_parent = await pl.run_checks(conn, LEGACY, PROBE, now=converted)
    assert _checks(report) == {"name": True, "partitioned": False}
    assert _checks(on_parent) == {"name": False}


@pytest.mark.asyncio
async def test_retention_cutoff_skips_trimmed_months(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 11, 28, tzinfo=UTC)
    monkeypatch.setattr(settings, "retention_enabled", True)
    monkeypatch.setattr(settings, "retention_usage_events_days", 30)
    monkeypatch.setattr(settings, "retention_audit_logs_days", 400)
    async with pg_engine.connect() as conn:
        usage = await pl.load_retention_cutoff(conn, "usage_events", now=now)
        audit = await pl.load_retention_cutoff(conn, "audit_logs", now=now)
        other = await pl.load_retention_cutoff(conn, PROBE, now=now)
        monkeypatch.setattr(settings, "retention_enabled", False)
        disabled = await pl.load_retention_cutoff(conn, "usage_events", now=now)
        await conn.rollback()
    assert usage == now - timedelta(days=30)
    assert audit is not None and audit <= now
    assert other is None and disabled is None


@pytest.mark.asyncio
async def test_failure_under_the_lock_rolls_back(
    pg_engine: AsyncEngine, converted: datetime, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A check that passes in the first read but fails under the lock drops nothing."""
    real = pl.run_checks
    calls: list[float] = []

    async def _flaky(*args: Any, **kwargs: Any) -> pl.LegacyDropReport:
        report = await real(*args, **kwargs)
        calls.append(float(kwargs["stat_interval_seconds"]))
        if len(calls) == 2:
            report.add("freshness", False, "simulated write under the lock")
        return report

    monkeypatch.setattr(pl, "run_checks", _flaky)
    report = await _run(pg_engine, converted, confirm=LEGACY)
    assert calls == [0, 0] and not report.ok and not report.dropped
    assert await _exists(pg_engine, LEGACY)
