"""Document relation sync status (1.4.0, R14-03)

Revision ID: 20261204_0001
Revises: 20261203_0005
Create Date: 2026-12-04 00:00:01.000000

Adds:

- ``documents.graph_relations_status`` (varchar(16), nullable): the outcome of the last
  document relation sync (``completed``, ``partial``, ``failed``, ``skipped``), written by
  the ``graph_relations`` ingestion stage and the ``documents.graph_relations_sync`` task.
  NULL means no sync has run yet, which is what every existing document has.

Data-safety notes:
- Additive: one nullable column without a default (metadata only on PostgreSQL, no table
  rewrite), added after ``SET LOCAL lock_timeout = '5s'``. No row changes and no CHECK
  constraint (the application writes values from ``GraphRelationsStatus`` only), so no scan
  of the large ``documents`` table.
- ``documents`` keeps its strict tenant policy (the column lives on an existing tenant
  table, so no new RLS registration is needed).

Rollback:
- ``downgrade`` drops the column, losing only the last sync outcome. The graph itself is
  untouched; a re-upgrade starts again from NULL and the next sync or backfill sets it.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261204_0001"
down_revision: str | None = "20261203_0005"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "documents"
COLUMN = "graph_relations_status"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(TABLE, sa.Column(COLUMN, sa.String(length=16), nullable=True))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column(TABLE, COLUMN)
