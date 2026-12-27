"""Index of document versions by the time they were indexed (automations, AU-01)

Revision ID: 20261228_0003
Revises: 20261227_0004
Create Date: 2026-12-28 00:00:03.000000

Data-safety notes:
- On PostgreSQL the index is built with ``CREATE INDEX CONCURRENTLY`` in an autocommit block, so
  reads and writes go on. A build that failed leaves an invalid index; repeating the migration
  drops it and builds it again.
- Versions from before this release keep an empty ``indexed_at``: no time is invented for them.

Rollback:
- ``downgrade`` drops the index; nothing depends on it for correctness.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261228_0003"
down_revision: str | None = "20261227_0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_INDEX = "idx_document_versions_org_indexed"
_TABLE = "document_versions"
_COLUMNS = ["organization_id", "indexed_at"]
_VALID = sa.text(
    "SELECT i.indisvalid FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        op.create_index(_INDEX, _TABLE, _COLUMNS)
        return
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET lock_timeout = '10s'")
        try:
            if op.get_bind().execute(_VALID, {"name": _INDEX}).scalar() is False:
                op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_document_versions_org_indexed")
            op.create_index(
                _INDEX,
                _TABLE,
                _COLUMNS,
                postgresql_concurrently=True,
                if_not_exists=True,
            )
        finally:
            op.execute("RESET lock_timeout")
            op.execute("RESET statement_timeout")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        op.drop_index(_INDEX, table_name=_TABLE)
        return
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_document_versions_org_indexed")
