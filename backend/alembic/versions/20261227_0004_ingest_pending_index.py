"""Partial index of synced items that wait for another download (connector expansion, C0c)

Revision ID: 20261227_0004
Revises: 20261227_0003
Create Date: 2026-12-27 00:00:04.000000

Data-safety notes:
- On PostgreSQL the index is built with ``CREATE INDEX CONCURRENTLY`` in an autocommit block, so
  reads and writes go on. A build that failed leaves an invalid index; repeating the migration
  drops it and builds it again.

Rollback:
- ``downgrade`` drops the index; nothing depends on it for correctness.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261227_0004"
down_revision: str | None = "20261227_0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_INDEX = "idx_external_items_ingest_pending"
_WAITING = sa.text("ingest_pending_at IS NOT NULL")
_VALID = sa.text(
    "SELECT i.indisvalid FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        op.create_index(_INDEX, "external_items", ["connection_id", "id"], sqlite_where=_WAITING)
        return
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET lock_timeout = '10s'")
        try:
            if op.get_bind().execute(_VALID, {"name": _INDEX}).scalar() is False:
                op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_external_items_ingest_pending")
            op.create_index(
                _INDEX,
                "external_items",
                ["connection_id", "id"],
                postgresql_where=_WAITING,
                postgresql_concurrently=True,
                if_not_exists=True,
            )
        finally:
            op.execute("RESET lock_timeout")
            op.execute("RESET statement_timeout")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        op.drop_index(_INDEX, table_name="external_items")
        return
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_external_items_ingest_pending")
