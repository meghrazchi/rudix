"""Per-step usage ledger of agent runs (1.3.0, R13-07)

Revision ID: 20261203_0005
Revises: 20261203_0004
Create Date: 2026-12-03 00:00:05.000000

Adds ``agent_runs.usage_ledger`` (JSON, nullable): one entry per model call, tool step, and
final answer of a run (counts, durations, tool and model names, outcome codes; never
arguments, results, prompts, or document text) and how many entries usage events already
counted. The run's usage event, Langfuse trace, and trace replay read it, and a worker that
resumes the run restores it.

Data-safety notes:
- Additive: one nullable column without a default (metadata only on PostgreSQL, no table
  rewrite), added after ``SET LOCAL lock_timeout = '5s'``. NULL means "no ledger", which is
  what every existing run has; the usage event of such a run reads its last tool output as
  before.
- ``agent_runs`` keeps its strict tenant policy; the column lives on an existing tenant
  table, so no new RLS registration is needed.

Rollback:
- ``downgrade`` drops the column and deletes the stored ledgers. Usage events already written
  keep their totals; trace replays lose their model-call events; a run in flight at the time
  of the downgrade restarts its ledger when resumed.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261203_0005"
down_revision: str | None = "20261203_0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "agent_runs"
COLUMN = "usage_ledger"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(TABLE, sa.Column(COLUMN, sa.JSON(), nullable=True))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column(TABLE, COLUMN)
