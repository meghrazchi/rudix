"""Progress, waiting state, and held deletions of connector syncs

Revision ID: 20261228_0006
Revises: 20261227_0004
Create Date: 2026-12-28 00:00:06.000000

Adds to ``connector_sync_runs``: ``last_progress_at``, ``retry_count``, ``deferral_count``,
``resume_count``, ``waiting_reason``, ``resume_at``, ``paging_state``, ``items_skipped`` and
``deletions_held``; to ``connector_sync_jobs``: ``deletions_held_run_id``.

Data-safety notes:
- Additive: nullable columns and integers with a constant default, so no row is rewritten.
  ``lock_timeout = '5s'`` bounds the locks. Old workers ignore the columns.

Rollback:
- ``downgrade`` drops the columns. Runs keep their checkpoints; waiting runs are resumed by
  the stale-run sweep as before. Deletions that were held are decided by the next full pass.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261228_0006"
down_revision: str | None = "20261227_0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_RUNS = "connector_sync_runs"
_COUNTS = ("retry_count", "deferral_count", "resume_count", "items_skipped", "deletions_held")


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(_RUNS, sa.Column("last_progress_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(_RUNS, sa.Column("waiting_reason", sa.String(32), nullable=True))
    op.add_column(_RUNS, sa.Column("resume_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(_RUNS, sa.Column("paging_state", sa.JSON(), nullable=True))
    for name in _COUNTS:
        op.add_column(_RUNS, sa.Column(name, sa.Integer(), nullable=False, server_default="0"))
    op.add_column(
        "connector_sync_jobs",
        sa.Column("deletions_held_run_id", sa.Uuid(as_uuid=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("connector_sync_jobs", "deletions_held_run_id")
    for name in reversed(_COUNTS):
        op.drop_column(_RUNS, name)
    op.drop_column(_RUNS, "paging_state")
    op.drop_column(_RUNS, "resume_at")
    op.drop_column(_RUNS, "waiting_reason")
    op.drop_column(_RUNS, "last_progress_at")
