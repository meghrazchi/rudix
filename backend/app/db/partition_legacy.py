"""Guarded drop of a pre-partition legacy table after a conversion (R10-02).

``partition_migration.swap`` keeps the old table as ``<t>_legacy_<yyyymm>``. This module
decides whether that copy can go and drops it; ``scripts/partition_table.py drop-legacy``
runs it, as a dry run unless the operator repeats the legacy name with ``--confirm``.
Nothing calls it automatically. Every check must pass:

``name``          the legacy name is ``<table>_legacy_YYYYMM`` (truncated like the swap
                  truncates it) and the table exists, is a plain table, and is not ``<table>``.
``partitioned``   ``<table>`` exists and is listed in ``pg_partitioned_table``.
``age``           the legacy table is at least ``min_age_days`` old. The swap writes no
                  comment on the legacy table, so the age comes from the suffix month and is
                  counted from the first day of the next month (the latest possible swap).
``month_counts``  for every month in the legacy table the replacement has at least as many
                  rows. Months that start before the retention cutoff of the table (the
                  shortest configured window, organisation overrides included, when
                  ``RETENTION_ENABLED`` is true) are reported and skipped: retention may have
                  trimmed them in the replacement.
``checksums``     per-month checksums (``partition_migration.month_checksums``) are equal for
                  every month the replacement has not changed since the swap. A month counts
                  as changed when the replacement holds a row in it with ``created_at`` or
                  ``updated_at`` after the legacy table's newest timestamp (the swap moment,
                  as closely as the data shows it).
``freshness``     the replacement's newest ``created_at`` is newer than the legacy table's,
                  no legacy row (inside the retention window) is missing from the
                  replacement, and no legacy row has a newer ``updated_at`` than its copy. A
                  row inserted into or updated in the legacy table after the swap fails here.
``legacy_idle``   the legacy table's ``pg_stat_user_tables`` write counters (inserts, updates,
                  deletes) are equal across two reads ``stat_interval_seconds`` apart.
``dependencies``  no foreign key, view, or column default of another table depends on the
                  legacy table (``pg_constraint``, ``pg_depend``).

The drop runs in one transaction under ``lock_timeout``: it takes ``ACCESS EXCLUSIVE`` on
the legacy table, runs the checks again under that lock, and drops it with ``RESTRICT``.
Output carries table names, counts and month labels only, never row contents.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.db.partition_migration import legacy_name, month_checksums
from app.db.partitioning import (
    DEFAULT_LOCK_TIMEOUT,
    add_months,
    is_partitioned,
    lock_timeout_sql,
    quote_identifier,
)

DEFAULT_MIN_AGE_DAYS = 30
DEFAULT_STAT_INTERVAL_SECONDS = 5.0
_SUFFIX = re.compile(r"_legacy_(\d{4})(\d{2})$")

_logger = get_logger("events.maintenance")


class _Refused(Exception):
    """A check failed under the lock; the drop transaction rolls back."""

    def __init__(self, report: LegacyDropReport) -> None:
        super().__init__("refused")
        self.report = report


@dataclass(frozen=True)
class LegacyCheck:
    name: str
    passed: bool
    detail: str


@dataclass
class LegacyDropReport:
    table: str
    legacy: str
    checks: list[LegacyCheck] = field(default_factory=list)
    sql: list[str] = field(default_factory=list)
    dropped: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(check.passed for check in self.checks)

    def add(self, name: str, passed: bool, detail: str) -> bool:
        self.checks.append(LegacyCheck(name, passed, detail))
        return passed


def parse_legacy_month(table: str, legacy: str) -> date | None:
    """Suffix month of ``legacy`` when it is exactly the swap's name for ``table``."""
    match = _SUFFIX.search(legacy)
    if match is None:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12 or year < 2000:
        return None
    if legacy_name(table, datetime(year, month, 1, tzinfo=UTC)) != legacy:
        return None
    return date(year, month, 1)


def legacy_age_days(month: date, *, now: datetime) -> float:
    """Days since the first day of the month after ``month`` (the latest possible swap)."""
    upper = add_months(month, 1)
    start = datetime(upper.year, upper.month, 1, tzinfo=UTC)
    return (now - start).total_seconds() / 86400


def drop_sql(legacy: str, *, lock_timeout: str = DEFAULT_LOCK_TIMEOUT) -> list[str]:
    table = quote_identifier(legacy)
    return [
        lock_timeout_sql(lock_timeout),
        f"LOCK TABLE {table} IN ACCESS EXCLUSIVE MODE",
        "-- the checks run again under the lock",
        f"DROP TABLE {table} RESTRICT",
    ]


def retention_cutoff(
    table: str,
    *,
    now: datetime,
    enabled: bool,
    windows: Mapping[str, int | None],
    overrides: Mapping[Any, int] | None = None,
) -> datetime | None:
    """Rows older than this may have been trimmed by retention; None when nothing is."""
    if not enabled:
        return None
    days = [windows.get(table), *(overrides or {}).values()]
    known = [int(d) for d in days if d is not None]
    return now - timedelta(days=min(known)) if known else None


async def load_retention_cutoff(
    conn: AsyncConnection, table: str, *, now: datetime
) -> datetime | None:
    """The cutoff from the app's retention settings (and audit-log organisation overrides)."""
    from app.domains.admin.repositories.retention import RetentionRepository
    from app.domains.admin.services.retention_service import (
        AUDIT_LOGS_TABLE,
        RETENTION_WINDOW_SETTINGS,
    )

    attribute = RETENTION_WINDOW_SETTINGS.get(table)
    if attribute is None:
        return None
    overrides: dict[Any, int] = {}
    if table == AUDIT_LOGS_TABLE and settings.retention_enabled:
        session = AsyncSession(bind=conn)
        overrides = dict(await RetentionRepository().audit_retention_overrides(session))
    return retention_cutoff(
        table,
        now=now,
        enabled=settings.retention_enabled,
        windows={table: getattr(settings, attribute)},
        overrides=overrides,
    )


def _month_start(label: str) -> datetime:
    year, month = label.split("-")
    return datetime(int(year), int(month), 1, tzinfo=UTC)


def compare_months(
    legacy: Mapping[str, tuple[int, str]],
    replacement: Mapping[str, tuple[int, str]],
    *,
    cutoff: datetime | None,
    changed: set[str],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """(short months, checksum mismatches, retention-skipped months, changed months)."""
    short, mismatched, skipped, unchanged_skipped = [], [], [], []
    for month in sorted(legacy):
        if cutoff is not None and _month_start(month) < cutoff:
            skipped.append(month)
            continue
        count, checksum = legacy[month]
        other = replacement.get(month)
        if other is None or other[0] < count:
            short.append(month)
            continue
        if month in changed:
            unchanged_skipped.append(month)
            continue
        if other[1] != checksum or other[0] != count:
            mismatched.append(month)
    return short, mismatched, skipped, unchanged_skipped


async def _scalar(conn: AsyncConnection, sql: str, **params: Any) -> Any:
    return (await conn.execute(text(sql), params)).scalar()


async def _columns(conn: AsyncConnection, table: str) -> set[str]:
    rows = await conn.execute(
        text(
            "SELECT attname FROM pg_attribute WHERE attrelid = CAST(:t AS regclass) "
            "AND attnum > 0 AND NOT attisdropped"
        ),
        {"t": table},
    )
    return {str(row[0]) for row in rows}


async def _write_counter(conn: AsyncConnection, table: str) -> int:
    await conn.execute(text("SELECT pg_stat_clear_snapshot()"))
    value = await _scalar(
        conn,
        "SELECT coalesce(n_tup_ins + n_tup_upd + n_tup_del, 0) FROM pg_stat_user_tables "
        "WHERE relid = CAST(:t AS regclass)",
        t=table,
    )
    return int(value or 0)


async def _dependency_counts(conn: AsyncConnection, legacy: str) -> tuple[int, int, int]:
    fks = await _scalar(
        conn,
        "SELECT count(*) FROM pg_constraint WHERE contype = 'f' "
        "AND confrelid = CAST(:t AS regclass) AND conrelid <> CAST(:t AS regclass)",
        t=legacy,
    )
    views = await _scalar(
        conn,
        "SELECT count(DISTINCT r.ev_class) FROM pg_depend d "
        "JOIN pg_rewrite r ON r.oid = d.objid "
        "WHERE d.classid = 'pg_rewrite'::regclass AND d.refclassid = 'pg_class'::regclass "
        "AND d.refobjid = CAST(:t AS regclass) AND r.ev_class <> CAST(:t AS regclass)",
        t=legacy,
    )
    defaults = await _scalar(
        conn,
        "SELECT count(*) FROM pg_depend s "
        "JOIN pg_depend u ON u.refobjid = s.objid AND u.refclassid = 'pg_class'::regclass "
        "AND u.classid = 'pg_attrdef'::regclass "
        "JOIN pg_attrdef ad ON ad.oid = u.objid "
        "WHERE s.classid = 'pg_class'::regclass AND s.refclassid = 'pg_class'::regclass "
        "AND s.refobjid = CAST(:t AS regclass) AND s.deptype IN ('a', 'i') "
        "AND ad.adrelid <> CAST(:t AS regclass)",
        t=legacy,
    )
    return int(fks or 0), int(views or 0), int(defaults or 0)


async def _changed_months(
    conn: AsyncConnection, table: str, marker: datetime | None, has_updated: bool
) -> set[str]:
    if marker is None:
        return set()
    where = "created_at > :m OR updated_at > :m" if has_updated else "created_at > :m"
    rows = await conn.execute(
        text(
            "SELECT DISTINCT to_char(date_trunc('month', created_at AT TIME ZONE 'UTC'), "
            f"'YYYY-MM') FROM {quote_identifier(table)} WHERE {where}"
        ),
        {"m": marker},
    )
    return {str(row[0]) for row in rows}


async def _freshness(
    conn: AsyncConnection,
    table: str,
    legacy: str,
    *,
    cutoff: datetime | None,
    has_updated: bool,
) -> tuple[bool, str]:
    q_table, q_legacy = quote_identifier(table), quote_identifier(legacy)
    newest_new = await _scalar(conn, f"SELECT max(created_at) FROM {q_table}")
    newest_old = await _scalar(conn, f"SELECT max(created_at) FROM {q_legacy}")
    newer = newest_old is None or (newest_new is not None and newest_new > newest_old)
    window = "l.created_at >= :cutoff AND " if cutoff is not None else ""
    params = {"cutoff": cutoff} if cutoff is not None else {}
    missing = await _scalar(
        conn,
        f"SELECT count(*) FROM {q_legacy} l WHERE {window}NOT EXISTS (SELECT 1 FROM "
        f"{q_table} r WHERE r.id = l.id AND r.created_at = l.created_at)",
        **params,
    )
    later = 0
    if has_updated:
        later = await _scalar(
            conn,
            f"SELECT count(*) FROM {q_legacy} l JOIN {q_table} r ON r.id = l.id "
            "AND r.created_at = l.created_at WHERE l.updated_at > r.updated_at",
        )
    passed = newer and int(missing or 0) == 0 and int(later or 0) == 0
    detail = (
        f"replacement newest is newer: {'yes' if newer else 'no'}; legacy rows missing from "
        f"the replacement: {int(missing or 0)}; legacy rows updated after their copy: "
        f"{int(later or 0)}"
    )
    return passed, detail


async def run_checks(
    conn: AsyncConnection,
    table: str,
    legacy: str,
    *,
    now: datetime,
    min_age_days: int = DEFAULT_MIN_AGE_DAYS,
    stat_interval_seconds: float = DEFAULT_STAT_INTERVAL_SECONDS,
    lock_timeout: str = DEFAULT_LOCK_TIMEOUT,
) -> LegacyDropReport:
    """Every check in order; stops after the first structural failure (name, partitioned)."""
    report = LegacyDropReport(
        table=table, legacy=legacy, sql=drop_sql(legacy, lock_timeout=lock_timeout)
    )
    month = parse_legacy_month(table, legacy)
    exists = await _scalar(conn, "SELECT to_regclass(:t) IS NOT NULL", t=legacy)
    plain = bool(exists) and not await is_partitioned(conn, legacy)
    if not report.add(
        "name",
        month is not None and bool(exists) and plain and legacy != table,
        f"{legacy} matches {table}_legacy_YYYYMM: {'yes' if month else 'no'}; "
        f"exists: {'yes' if exists else 'no'}; plain table: {'yes' if plain else 'no'}",
    ):
        return report
    assert month is not None
    replacement = bool(await _scalar(conn, "SELECT to_regclass(:t) IS NOT NULL", t=table))
    partitioned = replacement and await is_partitioned(conn, table)
    if not report.add(
        "partitioned",
        partitioned,
        f"{table} exists: {'yes' if replacement else 'no'}; "
        f"partitioned: {'yes' if partitioned else 'no'}",
    ):
        return report

    age = legacy_age_days(month, now=now)
    report.add(
        "age", age >= min_age_days, f"at least {max(age, 0):.0f} days, minimum {min_age_days}"
    )

    cutoff = await load_retention_cutoff(conn, table, now=now)
    has_updated = "updated_at" in await _columns(conn, legacy) and "updated_at" in (
        await _columns(conn, table)
    )
    marker_sql = (
        "SELECT max(greatest(created_at, updated_at))" if has_updated else "SELECT max(created_at)"
    )
    marker = await _scalar(conn, f"{marker_sql} FROM {quote_identifier(legacy)}")
    changed = await _changed_months(conn, table, marker, has_updated)
    old_months = await month_checksums(conn, legacy)
    new_months = await month_checksums(conn, table)
    short, mismatched, skipped, changed_skipped = compare_months(
        old_months, new_months, cutoff=cutoff, changed=changed
    )
    report.add(
        "month_counts",
        not short,
        f"legacy months: {len(old_months)}; replacement has fewer rows in: "
        f"{', '.join(short) or 'none'}; skipped (older than retention cutoff): "
        f"{', '.join(skipped) or 'none'}",
    )
    report.add(
        "checksums",
        not mismatched,
        f"checksum differs in: {', '.join(mismatched) or 'none'}; not compared (changed "
        f"since the swap): {', '.join(changed_skipped) or 'none'}",
    )
    fresh, detail = await _freshness(conn, table, legacy, cutoff=cutoff, has_updated=has_updated)
    report.add("freshness", fresh, detail)

    first = await _write_counter(conn, legacy)
    if stat_interval_seconds > 0:
        await asyncio.sleep(stat_interval_seconds)
    second = await _write_counter(conn, legacy)
    report.add(
        "legacy_idle",
        first == second,
        f"writes counted during {stat_interval_seconds:g}s: {max(second - first, 0)}",
    )

    fks, views, defaults = await _dependency_counts(conn, legacy)
    report.add(
        "dependencies",
        fks == views == defaults == 0,
        f"foreign keys: {fks}; views: {views}; column defaults of other tables: {defaults}",
    )
    return report


async def drop_legacy(
    engine: AsyncEngine,
    table: str,
    legacy: str,
    *,
    confirm: str | None,
    now: datetime,
    min_age_days: int = DEFAULT_MIN_AGE_DAYS,
    stat_interval_seconds: float = DEFAULT_STAT_INTERVAL_SECONDS,
    lock_timeout: str = DEFAULT_LOCK_TIMEOUT,
) -> LegacyDropReport:
    """Dry run unless ``confirm == legacy``; then lock, check again, and drop."""
    options: dict[str, Any] = {
        "now": now,
        "min_age_days": min_age_days,
        "stat_interval_seconds": stat_interval_seconds,
        "lock_timeout": lock_timeout,
    }
    async with engine.connect() as conn:
        report = await run_checks(conn, table, legacy, **options)
        await conn.rollback()
    if confirm != legacy or not report.ok:
        return report
    try:
        async with engine.begin() as conn:
            await conn.execute(text(lock_timeout_sql(lock_timeout)))
            await conn.execute(
                text(f"LOCK TABLE {quote_identifier(legacy)} IN ACCESS EXCLUSIVE MODE")
            )
            options["stat_interval_seconds"] = 0
            report = await run_checks(conn, table, legacy, **options)
            if not report.ok:
                raise _Refused(report)
            await conn.execute(text(f"DROP TABLE {quote_identifier(legacy)} RESTRICT"))
    except _Refused as refused:
        return refused.report
    report.dropped = True
    _logger.info("partition.legacy.dropped", table=table, legacy_table=legacy)
    return report
