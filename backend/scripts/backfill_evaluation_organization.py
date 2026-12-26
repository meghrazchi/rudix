#!/usr/bin/env python3
"""Fill ``organization_id`` on evaluation runs and results that still have none (R18-01).

Needed after a rolling deploy if rows were written without it, and before the contract step
that makes the columns NOT NULL. Batched (5000 rows, one commit per batch), only rows that are
still NULL, safe to rerun. Run it with ``DATABASE_MAINTENANCE_URL`` set to the BYPASSRLS role:
under the strict policy the application role cannot see rows without an organization.

Usage:
    python scripts/backfill_evaluation_organization.py [--batch-size 5000]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from contextlib import AbstractAsyncContextManager
from typing import TextIO

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.db.session import maintenance_session
from app.domains.evaluations.org_backfill import (
    DEFAULT_BATCH_SIZE,
    BackfillCounts,
    backfill_one_batch,
)

SessionScope = Callable[[], AbstractAsyncContextManager[AsyncSession]]


async def run(
    argv: Sequence[str] | None = None,
    *,
    session_scope: SessionScope = maintenance_session,
    out: TextIO = sys.stdout,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size must be at least 1")

    def _work(sync_session: Session) -> BackfillCounts:
        runs = results = 0
        while True:
            batch = backfill_one_batch(sync_session.connection(), batch_size=args.batch_size)
            sync_session.commit()  # one commit per batch
            if not (batch.runs or batch.results):
                return BackfillCounts(runs=runs, results=results)
            runs += batch.runs
            results += batch.results

    async with session_scope() as session:
        counts = await session.run_sync(_work)
    print(f"runs_updated={counts.runs} results_updated={counts.results}", file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
