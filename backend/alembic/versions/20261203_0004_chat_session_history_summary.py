"""Rolling history summary of a chat session (1.2.0, R12-09)

Revision ID: 20261203_0004
Revises: 20261203_0003
Create Date: 2026-12-03 00:00:04.000000

Adds:

- ``chat_sessions.history_summary`` (text, nullable): the rolling summary of the turns older
  than the recent window, used to turn a follow-up question into a standalone one
  (``CHAT_HISTORY_MODE=condense``). Written only by the ``chat.history.summarize`` task.
- ``chat_sessions.history_summary_message_count`` (integer, nullable): how many messages of
  the session, oldest first, the summary covers. The task only writes when the stored count
  is the one it read, so two runs never overwrite each other.

Data-safety notes:
- Additive: two nullable columns without a default (metadata only on PostgreSQL, no table
  rewrite), added after ``SET LOCAL lock_timeout = '5s'``. No row changes; NULL means "no
  summary yet", which is what every existing session has.
- ``chat_sessions`` keeps its strict tenant policy (the columns live on an existing tenant
  table, so no new RLS registration is needed). A summary is deleted with its session.

Rollback:
- ``downgrade`` drops both columns, deleting the stored summaries. Follow-up questions then
  use the recent turns only until summaries are written again after a re-upgrade; with
  ``CHAT_HISTORY_MODE=off`` (the default) nothing reads them.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261203_0004"
down_revision: str | None = "20261203_0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TABLE = "chat_sessions"
SUMMARY = "history_summary"
COUNT = "history_summary_message_count"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(TABLE, sa.Column(SUMMARY, sa.Text(), nullable=True))
    op.add_column(TABLE, sa.Column(COUNT, sa.Integer(), nullable=True))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column(TABLE, COUNT)
    op.drop_column(TABLE, SUMMARY)
