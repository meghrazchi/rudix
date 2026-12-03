"""Tracing and cost per organization (1.1.0, R11-10)

Revision ID: 20261203_0002
Revises: 20261203_0001
Create Date: 2026-12-03 00:00:02.000000

Adds:

- ``usage_events.credential_source`` (``organization``, ``platform``, ``mixed``; nullable)
  and ``usage_events.cached_input_tokens`` (nullable, non-negative): which key paid for a
  unit of work and how many input tokens the provider served from its prompt cache.
- ``org_observability_settings``: an organization's own Langfuse project (host, both keys
  encrypted with the model credential key ring, redaction mode, sample rate, capture switch).

Data-safety notes:
- Additive: two nullable columns (no rewrite, no backfill; existing rows stay NULL, meaning
  "unknown") and one new empty table. Check constraints on the new columns are added
  ``NOT VALID`` on PostgreSQL (existing rows are NULL anyway). Statements run after
  ``SET LOCAL lock_timeout = '5s'``.
- ``org_observability_settings`` gets the strict tenant policy of ``app.db.rls`` from a
  literal list (``tests/test_rls_coverage.py`` checks it against ``RLS_STRICT_TABLES_1_1_0``).
  ``deploy/sql/force_rls.sql`` was re-rendered to include it.

Rollback:
- ``downgrade`` drops the policy and the table (owners must enter their Langfuse keys again
  after a re-upgrade) and the two columns (the per-source breakdown of past usage is lost;
  tokens and costs stay).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261203_0002"
down_revision: str | None = "20261203_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("org_observability_settings",)
_USAGE_CHECKS: tuple[tuple[str, str], ...] = (
    (
        "usage_events_cached_input_tokens_non_negative",
        "cached_input_tokens IS NULL OR cached_input_tokens >= 0",
    ),
    (
        "usage_events_credential_source_allowed",
        "credential_source IS NULL OR credential_source IN ('organization', 'platform', 'mixed')",
    ),
)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _add_usage_columns() -> None:
    op.add_column(
        "usage_events", sa.Column("credential_source", sa.String(length=16), nullable=True)
    )
    op.add_column("usage_events", sa.Column("cached_input_tokens", sa.Integer(), nullable=True))
    if _is_postgresql():
        for name, condition in _USAGE_CHECKS:
            op.execute(
                f"ALTER TABLE usage_events ADD CONSTRAINT {name} CHECK ({condition}) NOT VALID"
            )


def _create_settings_table() -> None:
    op.create_table(
        "org_observability_settings",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("langfuse_host", sa.String(length=512), nullable=False),
        sa.Column("encrypted_langfuse_public_key", sa.Text(), nullable=False),
        sa.Column("encrypted_langfuse_secret_key", sa.Text(), nullable=False),
        sa.Column("encryption_key_id", sa.String(length=128), nullable=False),
        sa.Column("encryption_algorithm", sa.String(length=64), nullable=False),
        sa.Column("public_key_last4", sa.String(length=4), nullable=False),
        sa.Column(
            "langfuse_redaction_mode", sa.String(length=16), nullable=False, server_default="none"
        ),
        sa.Column("langfuse_sample_rate", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column(
            "langfuse_capture_input_output",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "updated_by_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "langfuse_redaction_mode IN ('none', 'inputs', 'all')",
            name="redaction_mode_allowed",
        ),
        sa.CheckConstraint(
            "langfuse_sample_rate >= 0 AND langfuse_sample_rate <= 1", name="sample_rate_range"
        ),
        sa.CheckConstraint("version >= 1", name="version_positive"),
    )
    op.create_index(
        "uq_org_observability_settings_org",
        "org_observability_settings",
        ["organization_id"],
        unique=True,
    )
    op.create_index(
        "idx_org_observability_settings_updated_by",
        "org_observability_settings",
        ["updated_by_id"],
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _add_usage_columns()
    _create_settings_table()
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        for table in STRICT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
        for name, _ in _USAGE_CHECKS:
            op.execute(f"ALTER TABLE usage_events DROP CONSTRAINT IF EXISTS {name}")
    op.drop_index(
        "idx_org_observability_settings_updated_by", table_name="org_observability_settings"
    )
    op.drop_index("uq_org_observability_settings_org", table_name="org_observability_settings")
    op.drop_table("org_observability_settings")
    with op.batch_alter_table("usage_events") as batch:
        batch.drop_column("cached_input_tokens")
        batch.drop_column("credential_source")
