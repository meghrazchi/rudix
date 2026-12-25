"""Topic facts of an activity event and the AI restriction of a document (1.9.0, R19-05, R19-06)

Revision ID: 20261220_0006
Revises: 20261220_0005
Create Date: 2026-12-20 00:00:06.000000

- ``ai_activity_events``: ``high_confidence_topic_ids`` and ``output_finding_count``, both
  nullable.
- ``documents``: ``restricted_from_ai`` (false) and ``data_scanned_at`` (NULL).
- Seeds the built-in ``restricted_topic`` policy, disabled, for every organization that already
  has built-in policies. An organization without them gets all of them on first use.

Data-safety notes:
- Every column is nullable or has a constant default, so PostgreSQL changes the catalogue only
  and rewrites no row. ``documents`` is locked for that moment, bounded by
  ``lock_timeout = '5s'``.
- ``idx_documents_ai_restricted`` is partial and empty when it is built, but building it reads
  ``documents`` once under a SHARE lock; it therefore has its own concurrent step.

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

INDEX = "idx_documents_ai_restricted"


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
    options = {
        "postgresql_where": sa.text("restricted_from_ai"),
        "sqlite_where": sa.text("restricted_from_ai"),
    }
    if not _is_postgresql():
        op.create_index(INDEX, "documents", ["organization_id", "id"], **options)
        return
    with op.get_context().autocommit_block():
        op.create_index(
            INDEX,
            "documents",
            ["organization_id", "id"],
            postgresql_concurrently=True,
            if_not_exists=True,
            **options,
        )


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index(INDEX, table_name="documents")
    op.execute(
        sa.text(
            "DELETE FROM ai_security_policies WHERE is_builtin AND detector = 'restricted_topic'"
        )
    )
    op.drop_column("documents", "data_scanned_at")
    op.drop_column("documents", "restricted_from_ai")
    op.drop_column("ai_activity_events", "output_finding_count")
    op.drop_column("ai_activity_events", "high_confidence_topic_ids")
