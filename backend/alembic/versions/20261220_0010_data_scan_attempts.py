"""Tries of the document a rescan is working on (1.9.0, R19-06)

Revision ID: 20261220_0010
Revises: 20261220_0009
Create Date: 2026-12-20 00:00:10.000000

A document whose scan ends its worker is passed over after a few tries.

Data-safety notes:
- Two columns with constant defaults on ``data_scan_runs``, a small table of this release: a
  catalogue change, no row is rewritten. ``lock_timeout = '5s'`` bounds the lock.

Rollback:
- ``downgrade`` drops both columns; an unfinished rescan goes on without counting tries.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261220_0010"
down_revision: str | None = "20261220_0009"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_TABLE = "data_scan_runs"


def _wait_briefly() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")


def upgrade() -> None:
    _wait_briefly()
    op.add_column(_TABLE, sa.Column("attempt_document_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column(
        _TABLE, sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0"))
    )


def downgrade() -> None:
    _wait_briefly()
    op.drop_column(_TABLE, "attempts")
    op.drop_column(_TABLE, "attempt_document_id")
