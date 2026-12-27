"""Retry of failed downloads and periodic full passes (connector expansion, C0c)

Revision ID: 20261227_0003
Revises: 20261227_0002
Create Date: 2026-12-27 00:00:03.000000

Adds ``external_items.ingest_pending_at`` and ``ingest_attempts`` and
``connector_sync_jobs.last_full_run_at``.

Data-safety notes:
- Additive: nullable columns and one with a constant default, so no row is rewritten.
  ``lock_timeout = '5s'`` bounds the locks.

Rollback:
- ``downgrade`` drops the columns. Downloads that were waiting are forgotten: a full resync
  does not read items again whose content did not change since.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261227_0003"
down_revision: str | None = "20261227_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "external_items", sa.Column("ingest_pending_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "external_items",
        sa.Column("ingest_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "connector_sync_jobs",
        sa.Column("last_full_run_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("connector_sync_jobs", "last_full_run_at")
    op.drop_column("external_items", "ingest_attempts")
    op.drop_column("external_items", "ingest_pending_at")
