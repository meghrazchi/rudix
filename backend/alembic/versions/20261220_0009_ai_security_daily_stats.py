"""Daily counts of AI Protect and the monitoring notice (1.9.0, R19-08, R19-12)

Revision ID: 20261220_0009
Revises: 20261220_0008
Create Date: 2026-12-20 00:00:09.000000

- ``ai_security_daily_stats``: counts per UTC day, filled by the engine and a nightly recount.
- ``ai_security_issues.source``: who acted when the issue was opened, filled for existing rows
  from their agent run, and an index for counting by the day of opening.
- ``org_ai_security_settings.show_monitoring_notice``: on by default.

Data-safety notes:
- The new columns have constant defaults: a catalogue change, no row is rewritten. The one
  ``UPDATE`` and the index touch ``ai_security_issues`` only, a small table of this release; its
  short locks are bounded by ``lock_timeout = '5s'``.
- The new table gets the strict tenant policy.
- Days before this migration have no counts and show as "no data". The nightly recount fills in
  the last days it covers.

Rollback:
- ``downgrade`` drops the counts, the source of the issues, and the notice setting.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import build_strict_policy_sql

revision: str = "20261220_0009"
down_revision: str | None = "20261220_0008"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("ai_security_daily_stats",)
_TABLE = STRICT_TABLES[0]
_ISSUES = "ai_security_issues"
_UUID = sa.Uuid(as_uuid=True)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        _TABLE,
        sa.Column("id", _UUID, primary_key=True),
        sa.Column(
            "organization_id",
            _UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("metric", sa.String(24), nullable=False),
        sa.Column("slot", sa.String(160), nullable=False),
        sa.Column("source", sa.String(16), nullable=True),
        sa.Column("agent_id", _UUID, nullable=True),
        sa.Column("policy_id", _UUID, nullable=True),
        sa.Column("threat_type", sa.String(48), nullable=True),
        sa.Column("topic_id", _UUID, nullable=True),
        sa.Column("confidence", sa.String(8), nullable=True),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "organization_id", "day", "slot", name="uq_ai_security_daily_stats_slot"
        ),
        sa.CheckConstraint(
            "metric IN ('issues_opened', 'topic_detected', 'engine_active', 'topics_active')",
            name="metric_allowed",
        ),
        sa.CheckConstraint("count >= 0", name="count_not_negative"),
    )
    op.add_column(
        _ISSUES, sa.Column("source", sa.String(16), nullable=False, server_default="assistant")
    )
    op.execute(sa.text(f"UPDATE {_ISSUES} SET source = 'agent' WHERE agent_run_id IS NOT NULL"))
    if _is_postgresql():  # SQLite cannot add a constraint to a table
        op.execute(
            f"ALTER TABLE {_ISSUES} ADD CONSTRAINT ck_ai_security_issues_source_allowed "
            "CHECK (source IN ('assistant', 'agent', 'mcp')) NOT VALID"
        )
        op.execute(
            f"ALTER TABLE {_ISSUES} VALIDATE CONSTRAINT ck_ai_security_issues_source_allowed"
        )
    op.create_index(
        "idx_ai_security_issues_org_created", _ISSUES, ["organization_id", "created_at"]
    )
    op.add_column(
        "org_ai_security_settings",
        sa.Column("show_monitoring_notice", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    if _is_postgresql():
        for statement in build_strict_policy_sql(_TABLE):
            op.execute(sa.text(statement))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("org_ai_security_settings", "show_monitoring_notice")
    op.drop_index("idx_ai_security_issues_org_created", table_name=_ISSUES)
    op.drop_column(_ISSUES, "source")  # and its check with it
    op.drop_table(_TABLE)
