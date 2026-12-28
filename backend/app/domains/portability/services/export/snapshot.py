"""The export snapshot: one REPEATABLE READ, READ ONLY transaction bound to the tenant.

On PostgreSQL the isolation level and read-only flag are passed to the first connection
checkout, before the session-context statement (``set_config('app.current_organization_id')``)
runs, so row-level security applies and the snapshot covers every later read. The read
replica is used when ``DATABASE_REPLICA_URL`` is set and its lag is within bounds (the same
routing decision as the reporting routes); otherwise the primary. Other dialects (SQLite in
tests) run the same reads in a plain transaction.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.tenant_context import bind_session_tenant

_logger = get_logger("portability.export")

SessionFactory = Callable[[], AsyncSession]


@dataclass(slots=True)
class Snapshot:
    session: AsyncSession
    snapshot_at: datetime
    source: str  # "replica" or "primary"


async def _choose_factory() -> tuple[SessionFactory, str]:
    from app.db import session as db_session
    from app.db.replica import choose_reporting_target

    decision = await choose_reporting_target()
    if decision.target == "replica" and db_session.get_reporting_engine() is not None:
        return db_session.ReportingSessionLocal, "replica"
    return db_session.SessionLocal, "primary"


@asynccontextmanager
async def open_snapshot(
    organization_id: UUID, *, session_factory: SessionFactory | None = None
) -> AsyncIterator[Snapshot]:
    """Yield a bound, read-only snapshot session; always rolled back and closed."""
    source = "custom"
    if session_factory is None:
        session_factory, source = await _choose_factory()
    session = session_factory()
    try:
        bind_session_tenant(session, organization_id)
        options: dict[str, Any] = {}
        if session.get_bind().dialect.name == "postgresql":
            options = {"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
        await session.connection(execution_options=options or None)
        # Force the snapshot now (PostgreSQL takes it at the first statement).
        await session.execute(text("SELECT 1"))
        snapshot_at = datetime.now(UTC)
        _logger.info("portability.export.snapshot", source=source)
        yield Snapshot(session=session, snapshot_at=snapshot_at, source=source)
    finally:
        await session.rollback()
        await session.close()
