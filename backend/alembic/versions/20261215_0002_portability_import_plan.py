"""Import plan and validation report column on portability jobs (1.7.0, R17-06)

Revision ID: 20261215_0002
Revises: 20261215_0001
Create Date: 2026-12-15 00:00:02.000000

Adds ``workspace_portability_jobs.plan`` (nullable JSON): the validation report and import
plan of a full import job (what will be created, skipped, re-issued and re-embedded).

Data-safety notes:
- Additive and nullable, no default and no rewrite. Existing rows keep NULL.

Rollback:
- ``downgrade`` drops the column; stored plans are lost and a validated import job must be
  validated again.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261215_0002"
down_revision: str | None = "20261215_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

JOBS = "workspace_portability_jobs"


def upgrade() -> None:
    op.add_column(JOBS, sa.Column("plan", sa.JSON(), nullable=True))


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.drop_column(JOBS, "plan")
        return
    with op.batch_alter_table(JOBS) as batch:
        batch.drop_column("plan")
