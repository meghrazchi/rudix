"""Batched, repeatable backfill of ``organization_id`` on evaluation runs and results (R18-01).

``evaluation_runs.organization_id`` is copied from the dataset (``evaluation_sets``) and
``evaluation_results.organization_id`` from the run. Each statement touches at most
``batch_size`` rows that are still NULL, so the function can be interrupted and called again
(the operator script ``scripts/backfill_evaluation_organization.py`` calls it; the migration
carries its own copy of the SQL). Rows whose parent has no organization are never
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


def _check_batch_size(batch_size: int) -> None:
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")


def backfill_one_batch(
    connection: Connection, *, batch_size: int = DEFAULT_BATCH_SIZE
) -> BackfillCounts:
    """One batch per table; a caller that owns the transaction commits between calls.

    Returns zero counts when nothing is left to fill. The role must see every organization's
    rows: use the maintenance (BYPASSRLS) role.
    """
    _check_batch_size(batch_size)
    runs = connection.execute(_RUNS_SQL, {"batch_size": batch_size}).rowcount
    results = connection.execute(_RESULTS_SQL, {"batch_size": batch_size}).rowcount
    return BackfillCounts(runs=runs, results=results)


def backfill_organization_ids(
    connection: Connection, *, batch_size: int = DEFAULT_BATCH_SIZE
) -> BackfillCounts:
    """Fill every NULL ``organization_id`` that can be derived; return the rows updated."""
    _check_batch_size(batch_size)
    runs = results = 0
    while True:
        batch = backfill_one_batch(connection, batch_size=batch_size)
        if not (batch.runs or batch.results):
            return BackfillCounts(runs=runs, results=results)
        runs += batch.runs
        results += batch.results
