"""Index of the documents that are restricted from AI (1.9.0, R19-06)

Revision ID: 20261220_0007
Revises: 20261220_0006
Create Date: 2026-12-20 00:00:07.000000

Data-safety notes:
- Additive only: one partial index on ``documents``, empty when it is built. Building it reads
  the table once, so on PostgreSQL it is built with ``CREATE INDEX CONCURRENTLY``, without a
  statement timeout and with ``lock_timeout = '10s'``.
- Rerun-safe: an interrupted concurrent build leaves an INVALID index behind. The upgrade drops
  an index of that name only when it is invalid, then creates it with ``IF NOT EXISTS``.

Rollback: ``downgrade`` drops the index. The code works without it, only slower.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261220_0007"
down_revision: str | None = "20261220_0006"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

INDEX = "idx_documents_ai_restricted"
_VALID = sa.text(
    "SELECT i.indisvalid FROM pg_index i "
    "JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relname = :name AND n.nspname = current_schema()"
)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    where = sa.text("restricted_from_ai")
    if not _is_postgresql():
        op.create_index(INDEX, "documents", ["organization_id", "id"], sqlite_where=where)
        return
    with op.get_context().autocommit_block():
        op.execute("SET statement_timeout = 0")
        op.execute("SET lock_timeout = '10s'")
        try:
            if op.get_bind().scalar(_VALID, {"name": INDEX}) is False:
                op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_documents_ai_restricted")
            op.create_index(
                INDEX,
                "documents",
                ["organization_id", "id"],
                postgresql_concurrently=True,
                postgresql_where=where,
                if_not_exists=True,
            )
        finally:
            op.execute("RESET lock_timeout")
            op.execute("RESET statement_timeout")


def downgrade() -> None:
    if not _is_postgresql():
        op.drop_index(INDEX, table_name="documents")
        return
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout = '10s'")
        try:
            op.execute("DROP INDEX CONCURRENTLY IF EXISTS idx_documents_ai_restricted")
        finally:
            op.execute("RESET lock_timeout")
