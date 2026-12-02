"""Organization-owned model provider credentials (1.1.0, R11-02)

Revision ID: 20261201_0001
Revises: 20261130_0002
Create Date: 2026-12-01 00:00:01.000000

Adds:

- ``org_provider_credentials``: one encrypted API key per organization and provider
  (``openai``, ``anthropic``, ``gemini``). ``provider`` and ``status`` are strings with
  CHECK constraints so a new provider needs no data migration. A partial unique index allows
  one non-revoked row per organization and provider.
- ``org_provider_credential_events``: append-only history without secret material.
- ``org_model_provider_settings.own_keys_only`` (boolean, default false).

Data-safety notes:
- Additive: two new empty tables and one ``NOT NULL`` column with a constant default on a
  small per-organization table (metadata-only on PostgreSQL 11+). Existing rows read false,
  which keeps today's behaviour. Statements run after ``SET LOCAL lock_timeout = '5s'``.
- Both tables get the strict tenant policy of ``app.db.rls`` from a literal list
  (``tests/test_rls_coverage.py`` checks it against ``RLS_STRICT_TABLES_1_1_0``).
  ``deploy/sql/force_rls.sql`` was re-rendered to include them.

Rollback:
- ``downgrade`` drops the policies, both tables, and the column. Every stored organization
  key and its history is lost; organizations fall back to the platform key. Run it only
  before keys are in use, or after exporting what the owners need to re-enter.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261201_0001"
down_revision: str | None = "20261130_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "org_provider_credentials",
    "org_provider_credential_events",
)
PROVIDERS = "'openai', 'anthropic', 'gemini'"
STATUSES = "'active', 'invalid', 'revoked'"
EVENT_TYPES = "'set', 'rotated', 'verified', 'verification_failed', 'revoked', 'marked_invalid'"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _uuid_fk(name: str, target: str, *, nullable: bool, ondelete: str) -> sa.Column:
    return sa.Column(
        name,
        sa.Uuid(as_uuid=True),
        sa.ForeignKey(target, ondelete=ondelete),
        nullable=nullable,
    )


def _create_credentials() -> None:
    op.create_table(
        "org_provider_credentials",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        _uuid_fk("organization_id", "organizations.id", nullable=False, ondelete="CASCADE"),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("encrypted_secret", sa.Text(), nullable=False),
        sa.Column("encryption_key_id", sa.String(length=128), nullable=False),
        sa.Column("encryption_algorithm", sa.String(length=64), nullable=False),
        sa.Column("secret_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("secret_last4", sa.String(length=4), nullable=False),
        sa.Column("base_url", sa.String(length=512), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        _uuid_fk("created_by_id", "users.id", nullable=True, ondelete="SET NULL"),
        _uuid_fk("updated_by_id", "users.id", nullable=True, ondelete="SET NULL"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            f"provider IN ({PROVIDERS})", name="ck_org_provider_credentials_provider_allowed"
        ),
        sa.CheckConstraint(
            f"status IN ({STATUSES})", name="ck_org_provider_credentials_status_allowed"
        ),
        sa.CheckConstraint("version >= 1", name="ck_org_provider_credentials_version_positive"),
    )
    op.create_index(
        "idx_org_provider_credentials_org_id", "org_provider_credentials", ["organization_id"]
    )
    op.create_index(
        "idx_org_provider_credentials_created_by", "org_provider_credentials", ["created_by_id"]
    )
    op.create_index(
        "idx_org_provider_credentials_updated_by", "org_provider_credentials", ["updated_by_id"]
    )
    op.create_index(
        "uq_org_provider_credentials_org_provider_live",
        "org_provider_credentials",
        ["organization_id", "provider"],
        unique=True,
        postgresql_where=sa.text("status != 'revoked'"),
        sqlite_where=sa.text("status != 'revoked'"),
    )


def _create_events() -> None:
    op.create_table(
        "org_provider_credential_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        _uuid_fk("organization_id", "organizations.id", nullable=False, ondelete="CASCADE"),
        _uuid_fk(
            "credential_id", "org_provider_credentials.id", nullable=False, ondelete="CASCADE"
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        _uuid_fk("actor_user_id", "users.id", nullable=True, ondelete="SET NULL"),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("secret_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            f"event_type IN ({EVENT_TYPES})",
            name="ck_org_provider_credential_events_type_allowed",
        ),
    )
    op.create_index(
        "idx_org_provider_credential_events_org_id",
        "org_provider_credential_events",
        ["organization_id"],
    )
    op.create_index(
        "idx_org_provider_credential_events_actor",
        "org_provider_credential_events",
        ["actor_user_id"],
    )
    op.create_index(
        "idx_org_provider_credential_events_credential",
        "org_provider_credential_events",
        ["credential_id", "created_at"],
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_credentials()
    _create_events()
    op.add_column(
        "org_model_provider_settings",
        sa.Column("own_keys_only", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        for table in STRICT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
    op.drop_column("org_model_provider_settings", "own_keys_only")
    op.drop_index(
        "idx_org_provider_credential_events_actor", table_name="org_provider_credential_events"
    )
    op.drop_index(
        "idx_org_provider_credential_events_credential",
        table_name="org_provider_credential_events",
    )
    op.drop_index(
        "idx_org_provider_credential_events_org_id", table_name="org_provider_credential_events"
    )
    op.drop_table("org_provider_credential_events")
    op.drop_index(
        "uq_org_provider_credentials_org_provider_live", table_name="org_provider_credentials"
    )
    op.drop_index("idx_org_provider_credentials_updated_by", table_name="org_provider_credentials")
    op.drop_index("idx_org_provider_credentials_created_by", table_name="org_provider_credentials")
    op.drop_index("idx_org_provider_credentials_org_id", table_name="org_provider_credentials")
    op.drop_table("org_provider_credentials")
