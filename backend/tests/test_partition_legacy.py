"""R10-02: argument parsing and SQL building of ``partition_table.py drop-legacy``.

No database: the PostgreSQL behaviour is in ``test_partition_legacy_pg.py``.
"""

from __future__ import annotations

import asyncio
import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import cast

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import partition_legacy as pl
from app.db.partition_migration import legacy_name

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "partition_table.py"
NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("partition_table_unit", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_parse_defaults_and_flags() -> None:
    script = _script()
    args = script._parse_args(
        ["drop-legacy", "usage_events", "--legacy", "usage_events_legacy_202609"]
    )
    assert (args.command, args.table, args.legacy) == (
        "drop-legacy",
        "usage_events",
        "usage_events_legacy_202609",
    )
    assert args.confirm is None and args.min_age_days == 30
    assert args.stat_interval_seconds == 5.0 and args.lock_timeout == "5s"
    args = script._parse_args(
        [
            "drop-legacy",
            "usage_events",
            "--legacy",
            "usage_events_legacy_202609",
            "--min-age-days",
            "0",
            "--confirm",
            "usage_events_legacy_202609",
            "--lock-timeout",
            "750ms",
        ]
    )
    assert args.confirm == "usage_events_legacy_202609" and args.min_age_days == 0


@pytest.mark.parametrize(
    "extra",
    [
        [],  # --legacy is required
        ["--legacy", "Bad-Name"],
        ["--legacy", "usage_events_legacy_202609", "--lock-timeout", "5 minutes"],
        ["--legacy", "usage_events_legacy_202609", "--min-age-days", "-1"],
        ["--legacy", "usage_events_legacy_202609", "--stat-interval-seconds", "-1"],
        ["--legacy", "usage_events_legacy_202609", "--confirm", "usage_events_legacy_202610"],
        ["--legacy", "usage_events_legacy_202609", "--confirm", ""],
    ],
)
def test_usage_errors_exit_two(extra: list[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        _script()._parse_args(["drop-legacy", "usage_events", *extra])
    assert excinfo.value.code == 2


def test_drop_sql_uses_lock_timeout_and_restrict() -> None:
    assert pl.drop_sql("usage_events_legacy_202609", lock_timeout="2s") == [
        "SET LOCAL lock_timeout = '2s'",
        'LOCK TABLE "usage_events_legacy_202609" IN ACCESS EXCLUSIVE MODE',
        "-- the checks run again under the lock",
        'DROP TABLE "usage_events_legacy_202609" RESTRICT',
    ]
    with pytest.raises(ValueError):
        pl.drop_sql("x; DROP TABLE users")
    with pytest.raises(ValueError):
        pl.drop_sql("usage_events_legacy_202609", lock_timeout="1h")


def test_parse_legacy_month() -> None:
    assert pl.parse_legacy_month("usage_events", "usage_events_legacy_202609") == date(2026, 9, 1)
    assert pl.parse_legacy_month("usage_events", "audit_logs_legacy_202609") is None
    assert pl.parse_legacy_month("usage_events", "usage_events_legacy_202613") is None
    assert pl.parse_legacy_month("usage_events", "usage_events_legacy_199912") is None
    assert pl.parse_legacy_month("usage_events", "usage_events_old") is None
    long_table = "t" * 63
    truncated = legacy_name(long_table, datetime(2026, 9, 1, tzinfo=UTC))
    assert len(truncated) == 63
    assert pl.parse_legacy_month(long_table, truncated) == date(2026, 9, 1)


def test_age_counts_from_the_month_after_the_suffix() -> None:
    assert pl.legacy_age_days(date(2026, 9, 1), now=datetime(2026, 10, 31, tzinfo=UTC)) == 30
    assert pl.legacy_age_days(date(2026, 11, 1), now=NOW) < 0


def test_retention_cutoff_is_the_shortest_window() -> None:
    windows = {"usage_events": 90}
    assert pl.retention_cutoff("usage_events", now=NOW, enabled=True, windows=windows) == (
        NOW - timedelta(days=90)
    )
    assert pl.retention_cutoff(
        "audit_logs", now=NOW, enabled=True, windows={"audit_logs": 365}, overrides={1: 60}
    ) == NOW - timedelta(days=60)
    assert pl.retention_cutoff("usage_events", now=NOW, enabled=False, windows=windows) is None
    assert pl.retention_cutoff("usage_events", now=NOW, enabled=True, windows={}) is None


def test_compare_months() -> None:
    legacy = {"2026-07": (5, "a"), "2026-08": (5, "b"), "2026-09": (5, "c"), "2026-10": (5, "d")}
    replacement = {
        "2026-07": (1, "x"),
        "2026-08": (4, "b"),
        "2026-09": (5, "z"),
        "2026-10": (7, "e"),
    }
    short, mismatched, skipped, changed = pl.compare_months(
        legacy, replacement, cutoff=datetime(2026, 7, 20, tzinfo=UTC), changed={"2026-10"}
    )
    assert (short, mismatched, skipped, changed) == (
        ["2026-08"],
        ["2026-09"],
        ["2026-07"],
        ["2026-10"],
    )
    # A month missing from the replacement is short; without a cutoff nothing is skipped.
    short, *_ = pl.compare_months({"2026-07": (1, "a")}, {}, cutoff=None, changed=set())
    assert short == ["2026-07"]


def test_empty_legacy_table_has_no_changed_months() -> None:
    # No legacy timestamp (empty table): nothing is queried and no month counts as changed.
    conn = cast(AsyncConnection, None)
    assert asyncio.run(pl._changed_months(conn, "t", None, True)) == set()


def test_report_printing_and_exit_codes(capsys: pytest.CaptureFixture[str]) -> None:
    script = _script()
    report = pl.LegacyDropReport("t", "t_legacy_202609", sql=pl.drop_sql("t_legacy_202609"))
    assert not report.ok  # no checks yet
    report.add("name", True, "matches")
    assert script._print_legacy_report(report) == 0
    out = capsys.readouterr().out
    assert "check name: ok (matches)" in out and "DRY RUN" in out and "BEGIN;" in out
    report.add("freshness", False, "legacy rows missing from the replacement: 1")
    assert script._print_legacy_report(report) == 1
    assert "check freshness: FAILED" in capsys.readouterr().out
    report.checks.pop()
    report.dropped = True
    assert script._print_legacy_report(report) == 0
    assert "dropped: t_legacy_202609" in capsys.readouterr().out
