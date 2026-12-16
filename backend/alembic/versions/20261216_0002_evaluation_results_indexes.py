"""Evaluation results: organization index and unique run item (1.8.0, R18-01)

Revision ID: 20261216_0002
Revises: 20261216_0001
Create Date: 2026-12-16 00:00:02.000000

Adds to the large ``evaluation_results`` table:

- ``idx_evaluation_results_org`` on ``organization_id``.
- The unique constraint ``uq_evaluation_results_run_item_id`` on ``run_item_id``, so writing
  the result of a run item is an upsert and never a duplicate.

Data-safety notes:
- Additive. On PostgreSQL both indexes are built with ``CREATE INDEX CONCURRENTLY`` inside an
  autocommit block (the ``20261128_0003`` pattern, ``statement_timeout = 0`` and
  ``lock_timeout = '10s'``), and the unique constraint is attached with
  ``ADD CONSTRAINT ... UNIQUE USING INDEX``, which only takes a short lock.
- Rerun-safe: an INVALID leftover of a failed concurrent build is dropped first, an existing
  valid index is kept, and the constraint is added only when it is missing. ``run_item_id`` is
  NULL on every existing row; NULLs never collide in a unique index.

Rollback:
- ``downgrade`` drops the constraint and the index. Nothing depends on them for correctness
  until the run engine of this release writes results by run item.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261216_0002"
down_revision: str | None = "20261216_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "evaluation_results"
ORG_INDEX = "idx_evaluation_results_org"
UNIQUE = "uq_evaluation_results_run_item_id"

_INDEX_VALID_SQL = sa.text(
    "SELECT i.indisvalid FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)
_CONSTRAINT_EXISTS_SQL = sa.text(
    "SELECT 1 FROM pg_constraint WHERE conname = :name AND conrelid = CAST(:table AS regclass)"
)


def _drop_if_invalid(name: str) -> None:
    valid = op.get_bind().execute(_INDEX_VALID_SQL, {"name": name}).scalar()
    if valid is False:
        op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"')


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        with op.batch_alter_table(TABLE) as batch:
            batch.create_index(ORG_INDEX, ["organization_id"])
            batch.create_unique_constraint(UNIQUE, ["run_item_id"])
        return
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET lock_timeout = '10s'")
        try:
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
            exists = (
                op.get_bind()
                .execute(_CONSTRAINT_EXISTS_SQL, {"name": UNIQUE, "table": TABLE})
                .scalar()
            )
            if not exists:
                op.execute(
                    f"ALTER TABLE {TABLE} ADD CONSTRAINT {UNIQUE} UNIQUE USING INDEX {UNIQUE}"
                )
        finally:
            op.execute("RESET lock_timeout")
            op.execute("RESET statement_timeout")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        with op.batch_alter_table(TABLE) as batch:
            batch.drop_constraint(UNIQUE, type_="unique")
            batch.drop_index(ORG_INDEX)
        return
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_constraint(UNIQUE, TABLE, type_="unique")
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10s'")
        try:
            op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{ORG_INDEX}"')
        finally:
            op.execute("RESET lock_timeout")
