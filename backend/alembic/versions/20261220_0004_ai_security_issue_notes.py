"""Triage notes of AI Protect issues (1.9.0, R19-04)

Revision ID: 20261220_0004
Revises: 20261220_0003
Create Date: 2026-12-20 00:00:04.000000

Data-safety notes:
- Additive: one new empty table with the strict tenant policy. The foreign keys take a brief
  lock on ``organizations`` and ``users``, bounded by ``lock_timeout = '5s'``.

Rollback:
- ``downgrade`` drops the table with every note.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import build_strict_policy_sql

revision: str = "20261220_0004"
down_revision: str | None = "20261220_0003"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("ai_security_issue_notes",)
_UUID = sa.Uuid(as_uuid=True)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "ai_security_issue_notes",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "organization_id",
            _UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "issue_id",
            _UUID,
            sa.ForeignKey("ai_security_issues.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "author_user_id", _UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("body", sa.String(4000), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Index("idx_ai_security_issue_notes_issue", "issue_id", "created_at"),
        sa.Index("idx_ai_security_issue_notes_org", "organization_id"),
        sa.Index("idx_ai_security_issue_notes_author", "author_user_id"),
    )
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(sa.text(statement))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(STRICT_TABLES):
        op.drop_table(table)
