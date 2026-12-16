"""Batched, repeatable backfill of ``organization_id`` on evaluation runs and results (R18-01).

``evaluation_runs.organization_id`` is copied from the dataset (``evaluation_sets``) and
``evaluation_results.organization_id`` from the run. Each statement touches at most
``batch_size`` rows that are still NULL, so the function can be interrupted and called again
(the migration calls it; an operator can too). Rows whose parent has no organization are never
selected, which guarantees that the loop ends.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import Connection

DEFAULT_BATCH_SIZE = 5000

_RUNS_SQL = sa.text(
    """
    UPDATE evaluation_runs
    SET organization_id = (
        SELECT s.organization_id FROM evaluation_sets s
        WHERE s.id = evaluation_runs.evaluation_set_id
    )
    WHERE id IN (
        SELECT r.id FROM evaluation_runs r
        WHERE r.organization_id IS NULL
          AND EXISTS (SELECT 1 FROM evaluation_sets s WHERE s.id = r.evaluation_set_id)
        LIMIT :batch_size
    )
    """
)

_RESULTS_SQL = sa.text(
    """
    UPDATE evaluation_results
    SET organization_id = (
        SELECT r.organization_id FROM evaluation_runs r
        WHERE r.id = evaluation_results.evaluation_run_id
    )
    WHERE id IN (
        SELECT e.id FROM evaluation_results e
        WHERE e.organization_id IS NULL
          AND EXISTS (
            SELECT 1 FROM evaluation_runs r
            WHERE r.id = e.evaluation_run_id AND r.organization_id IS NOT NULL
          )
        LIMIT :batch_size
    )
    """
)


@dataclass(frozen=True, slots=True)
class BackfillCounts:
    runs: int
    results: int


def _run_batches(connection: Connection, statement: sa.TextClause, batch_size: int) -> int:
    total = 0
    while True:
        updated = connection.execute(statement, {"batch_size": batch_size}).rowcount
        if not updated:
            return total
        total += updated


def backfill_organization_ids(
    connection: Connection, *, batch_size: int = DEFAULT_BATCH_SIZE
) -> BackfillCounts:
    """Fill every NULL ``organization_id`` that can be derived; return the rows updated."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    runs = _run_batches(connection, _RUNS_SQL, batch_size)
    results = _run_batches(connection, _RESULTS_SQL, batch_size)
    return BackfillCounts(runs=runs, results=results)
