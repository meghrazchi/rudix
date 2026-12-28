"""Evaluation runs: organization backfill, validation, indexes, strict RLS (1.8.0, R18-01)

Revision ID: 20261216_0002
Revises: 20261216_0001
Create Date: 2026-12-16 00:00:02.000000

Second half of the run data model, kept out of ``20261216_0001`` so that the schema change
is transactional and this part can commit step by step:

1. ``evaluation_runs.organization_id`` is copied from the dataset and
   ``evaluation_results.organization_id`` from the run, in batches of 5000 rows, one commit
   per batch (autocommit block). Only rows that are still NULL are touched, so the step can be
   interrupted and rerun, also by hand (``scripts/backfill_evaluation_organization.py``).
2. The two foreign keys added ``NOT VALID`` on ``evaluation_results`` are validated (a
   SHARE UPDATE EXCLUSIVE lock, writes continue).
3. ``idx_evaluation_results_org`` and the unique constraint ``uq_evaluation_results_run_item_id``
   are built with ``CREATE INDEX CONCURRENTLY``; the constraint is attached with
   ``ADD CONSTRAINT ... UNIQUE USING INDEX``.
4. The strict tenant policy of ``app.db.rls`` is created on ``evaluation_runs``,
   ``evaluation_run_items`` and ``evaluation_results``.

Data-safety notes:
- Additive. The migration role must bypass row-level security or own the tables (the usual
  migration owner does), because the backfill runs before the policies exist and must see
  rows of every organization. A later rerun by hand needs the maintenance (BYPASSRLS) role.
- Rerun-safe: batches skip finished rows, an INVALID leftover of a failed concurrent build is
  dropped first, existing valid indexes and the constraint are kept, ``VALIDATE CONSTRAINT``
  on a valid constraint is a no-op, and the policies are dropped and created again.
- ``run_item_id`` is NULL on every existing row; NULLs never collide in a unique index.
- The policy list literal below is checked against ``RLS_STRICT_TABLES_1_8_0`` by
  ``tests/test_rls_coverage.py``; ``deploy/sql/force_rls.sql`` was re-rendered.

Rollback:
- ``downgrade`` drops the policies and turns row-level security off on the evaluation tables
  (so the application role sees its rows again once the previous release runs), then drops the
  constraint and the index with ``IF EXISTS`` so a retry after a partial failure works.
  Backfilled organization ids stay until ``20261216_0001`` is downgraded too.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261216_0002"
down_revision: str | None = "20261216_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("evaluation_runs", "evaluation_run_items", "evaluation_results")
TABLE = "evaluation_results"
ORG_INDEX = "idx_evaluation_results_org"
UNIQUE = "uq_evaluation_results_run_item_id"
RESULT_FKS: tuple[str, ...] = (
    "fk_evaluation_results_organization_id_organizations",
    "fk_evaluation_results_run_item_id_evaluation_run_items",
)
BATCH_SIZE = 5000

# Inlined on purpose: a migration must not change when application code changes.
BACKFILL_RUNS_SQL = """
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
BACKFILL_RESULTS_SQL = """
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

_INDEX_VALID_SQL = sa.text(
    "SELECT i.indisvalid FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)
_CONSTRAINT_EXISTS_SQL = sa.text(
    "SELECT 1 FROM pg_constraint WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
)


def _backfill() -> None:
    bind = op.get_bind()
    for statement in (BACKFILL_RUNS_SQL, BACKFILL_RESULTS_SQL):
        while bind.execute(sa.text(statement), {"batch_size": BATCH_SIZE}).rowcount:
            pass


def _drop_if_invalid(name: str) -> None:
    valid = op.get_bind().execute(_INDEX_VALID_SQL, {"name": name}).scalar()
    if valid is False:
        op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"')


def _upgrade_postgresql() -> None:
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET lock_timeout = '10s'")
        try:
            _backfill()
            for name in RESULT_FKS:
                op.execute(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT {name}")
            _drop_if_invalid(ORG_INDEX)
            op.create_index(
                ORG_INDEX,
                TABLE,
                ["organization_id"],
                postgresql_concurrently=True,
                if_not_exists=True,
            )
            _drop_if_invalid(UNIQUE)
            op.create_index(
                UNIQUE,
                TABLE,
                ["run_item_id"],
                unique=True,
                postgresql_concurrently=True,
                if_not_exists=True,
            )
            bind = op.get_bind()
            if not bind.execute(_CONSTRAINT_EXISTS_SQL, {"name": UNIQUE, "table": TABLE}).scalar():
                op.execute(
                    f"ALTER TABLE {TABLE} ADD CONSTRAINT {UNIQUE} UNIQUE USING INDEX {UNIQUE}"
                )
        finally:
            op.execute("RESET lock_timeout")
            op.execute("RESET statement_timeout")
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in STRICT_TABLES:
        for statement in build_strict_policy_sql(table):
            op.execute(statement)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        _backfill()
        with op.batch_alter_table(TABLE) as batch:
            batch.create_index(ORG_INDEX, ["organization_id"])
            batch.create_unique_constraint(UNIQUE, ["run_item_id"])
        return
    _upgrade_postgresql()


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        with op.batch_alter_table(TABLE) as batch:
            batch.drop_constraint(UNIQUE, type_="unique")
            batch.drop_index(ORG_INDEX)
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in STRICT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {UNIQUE}")
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10s'")
        try:
            op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{UNIQUE}"')
            op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{ORG_INDEX}"')
        finally:
            op.execute("RESET lock_timeout")
