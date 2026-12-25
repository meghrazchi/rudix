"""Topic facts of an activity event and the AI restriction of a document (1.9.0, R19-05, R19-06)

Revision ID: 20261220_0006
Revises: 20261220_0005
Create Date: 2026-12-20 00:00:06.000000

- ``ai_activity_events``: ``high_confidence_topic_ids`` and ``output_finding_count``, both
  nullable.
- ``documents``: ``restricted_from_ai`` (false) and ``data_scanned_at`` (NULL).
- ``ai_security_engine_state``: ``topics_sequence`` and ``topics_dispatched_at``, the cursor and
  the lease of the step that adds topics. It starts where the evaluation stands.
- Seeds the built-in ``restricted_topic`` policy, disabled, for every organization that already
  has built-in policies. An organization without them gets all of them on first use.

Data-safety notes:
- Every column is nullable or has a constant default, so PostgreSQL changes the catalogue only
  and rewrites no row. ``documents`` is locked for that moment, bounded by
  ``lock_timeout = '5s'``.
- ``ai_security_engine_state`` has one row per organization; it is updated once.
- Everything runs in one transaction, so an interrupted upgrade leaves nothing behind. The
  index on ``documents`` is built concurrently and has its own revision, ``20261220_0007``.

Rollback:
- ``downgrade`` removes the columns: documents that a policy kept out of assistant and agent
  retrieval become available to them again. It deletes the seeded policies.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261220_0006"
down_revision: str | None = "20261220_0005"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STATE = "ai_security_engine_state"
CHECK = "ck_ai_security_engine_state_topics_not_ahead"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "ai_activity_events", sa.Column("high_confidence_topic_ids", sa.JSON(), nullable=True)
    )
    op.add_column(
        "ai_activity_events", sa.Column("output_finding_count", sa.Integer(), nullable=True)
    )
    op.add_column(
        "documents",
        sa.Column(
            "restricted_from_ai", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )
    op.add_column(
        "documents", sa.Column("data_scanned_at", sa.DateTime(timezone=True), nullable=True)
    )
    new_id = "gen_random_uuid()" if _is_postgresql() else "lower(hex(randomblob(16)))"
    op.execute(
        sa.text(
            "INSERT INTO ai_security_policies (id, organization_id, name, detector, is_builtin, "
            "enabled, severity, thresholds, applies_to, agent_ids, action, version) "
            f"SELECT {new_id}, organization_id, 'Restricted topic', 'restricted_topic', "
            "true, false, 'medium', '{}', 'all', '[]', 'record', 1 FROM "
            "(SELECT DISTINCT organization_id FROM ai_security_policies WHERE is_builtin) AS known "
            "WHERE NOT EXISTS (SELECT 1 FROM ai_security_policies AS taken WHERE "
            "taken.organization_id = known.organization_id AND taken.name = 'Restricted topic')"
        )
    )
    op.add_column(
        STATE,
        sa.Column("topics_sequence", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        STATE, sa.Column("topics_dispatched_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(sa.text(f"UPDATE {STATE} SET topics_sequence = processed_sequence"))
    if _is_postgresql():
        op.create_check_constraint(op.f(CHECK), STATE, "topics_sequence <= processed_sequence")


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    if _is_postgresql():
        op.drop_constraint(op.f(CHECK), STATE, type_="check")
    op.drop_column(STATE, "topics_dispatched_at")
    op.drop_column(STATE, "topics_sequence")
    op.execute(
        sa.text(
            "DELETE FROM ai_security_policies WHERE is_builtin AND detector = 'restricted_topic'"
        )
    )
    op.drop_column("documents", "data_scanned_at")
    op.drop_column("documents", "restricted_from_ai")
    op.drop_column("ai_activity_events", "output_finding_count")
    op.drop_column("ai_activity_events", "high_confidence_topic_ids")
