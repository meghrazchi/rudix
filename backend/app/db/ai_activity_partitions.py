"""Partition maintenance of ``ai_activity_events`` (R19-02).

The table has one partition per UTC month and a default partition. The migration creates
three SQL functions owned by the schema owner (``SECURITY DEFINER``), because the roles that
run the daily task (``rudix_maintenance``, or ``rudix_app`` without a split) may not create or
drop tables themselves:

- ``ai_activity_ensure_partition(month)``: creates the month's partition with the strict tenant
  policy; rows of that month that landed in the default partition are moved into it.
- ``ai_activity_drop_partitions(cutoff)``: drops monthly partitions that end at or before
  ``cutoff``.

If the task never runs, inserts still succeed: they land in the default partition, and
``rudix_partition_missing{table="ai_activity_events"}`` turns 1 and alerts. On SQLite (tests)
the table is not partitioned and every function here does nothing.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.partitioning import add_months, month_start, report_missing_partition

TABLE = "ai_activity_events"


async def ensure_event_partitions(
    conn: AsyncConnection, *, now: datetime, months_ahead: int
) -> list[str]:
    """Create this month's and the next ``months_ahead`` partitions; return the new months."""
    if conn.dialect.name != "postgresql":
        return []
    created: list[str] = []
    for offset in range(months_ahead + 1):
        month = add_months(month_start(now), offset)
        result = await conn.execute(
            text("SELECT ai_activity_ensure_partition(CAST(:month AS date))"), {"month": month}
        )
        if result.scalar():
            created.append(month.isoformat())
    await report_missing_partition(conn, TABLE, now=now)
    return created


async def drop_event_partitions(conn: AsyncConnection, *, cutoff: datetime) -> int:
    """Drop the monthly partitions that hold nothing newer than ``cutoff``."""
    if conn.dialect.name != "postgresql":
        return 0
    result = await conn.execute(
        text("SELECT ai_activity_drop_partitions(CAST(:cutoff AS timestamptz))"),
        {"cutoff": cutoff},
    )
    return int(result.scalar() or 0)
