"""Partition maintenance of ``ai_activity_events`` (R19-02).

The table has one partition per UTC month and a default partition. The migration creates
two SQL functions owned by the schema owner (``SECURITY DEFINER``), because the roles that
run the daily tasks may not create or drop tables themselves. Only the owner and
``rudix_maintenance`` may call them: an installation with separate database roles must set
``DATABASE_MAINTENANCE_URL``.

- ``ai_activity_ensure_partition(month)``: creates the month's partition with the strict tenant
  policy; rows of that month that landed in the default partition are moved into it.
- ``ai_activity_drop_partition(cutoff)``: drops the oldest monthly partition that ends at or
  before ``cutoff`` and returns its name.

Each call handles one partition, waits at most two seconds for its locks, and belongs in its own
transaction (see ``app/application/ai_security/retention.py``).

If the task never runs, inserts still succeed: they land in the default partition, and
``rudix_partition_missing{table="ai_activity_events"}`` turns 1 and alerts. On SQLite (tests)
the table is not partitioned and every function here does nothing.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db.partitioning import report_missing_partition

TABLE = "ai_activity_events"


async def ensure_event_partition(conn: AsyncConnection, month: date) -> bool:
    """Create the month's partition; False when it exists."""
    if conn.dialect.name != "postgresql":
        return False
    result = await conn.execute(
        text("SELECT ai_activity_ensure_partition(CAST(:month AS date))"), {"month": month}
    )
    return bool(result.scalar())


async def report_missing_event_partition(conn: AsyncConnection, *, now: datetime) -> None:
    if conn.dialect.name == "postgresql":
        await report_missing_partition(conn, TABLE, now=now)


async def drop_event_partition(conn: AsyncConnection, *, cutoff: datetime) -> str | None:
    """Drop the oldest monthly partition that holds nothing newer than ``cutoff``."""
    if conn.dialect.name != "postgresql":
        return None
    result = await conn.execute(
        text("SELECT ai_activity_drop_partition(CAST(:cutoff AS timestamptz))"),
        {"cutoff": cutoff},
    )
    name: str | None = result.scalar()
    return name
