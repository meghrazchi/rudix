"""Who can see a synced item in its source (connector expansion, C0a)

Revision ID: 20261227_0002
Revises: 20261227_0001
Create Date: 2026-12-27 00:00:02.000000

Adds the people and groups of connected sources, group members, one access row per synced item
with its readers, and ``connector_connections.source_access_policy``.

Data-safety notes:
- Additive: four new tables with the strict tenant policy and one column with a constant
  default (no row is rewritten). ``lock_timeout = '5s'`` bounds the locks.
- Existing connections get ``record_only``: nobody gains or loses access through this
  migration. Items without an access row read as unknown.

Rollback:
- ``downgrade`` drops the tables and the column. Connections that enforced source access follow
  collections and roles again, which can WIDEN access: disconnect such sources first.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import build_strict_policy_sql

revision: str = "20261227_0002"
down_revision: str | None = "20261227_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "external_principals",
    "external_group_members",
    "external_item_access",
    "external_item_readers",
)
_CONNECTIONS = "connector_connections"
_POLICY_CHECK = "ck_connector_connections_source_access_policy_allowed"
_POLICY_CONDITION = "source_access_policy IN ('record_only', 'enforced', 'open')"
_UUID = sa.Uuid(as_uuid=True)
_TIME = sa.DateTime(timezone=True)


def _parent(name: str, target: str) -> sa.Column:
    return sa.Column(name, _UUID, sa.ForeignKey(f"{target}.id", ondelete="CASCADE"), nullable=False)


def _create(table: str, *parts: sa.schema.SchemaItem) -> None:
    op.create_table(
        table,
        sa.Column("id", _UUID, primary_key=True),
        _parent("organization_id", "organizations"),
        *parts,
        sa.Column("created_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TIME, server_default=sa.func.now(), nullable=False),
    )


def _create_tables() -> None:
    _create(
        "external_principals",
        _parent("connection_id", _CONNECTIONS),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("provider_id", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column("members_synced_at", _TIME, nullable=True),
        sa.UniqueConstraint(
            "connection_id", "kind", "provider_id", name="uq_external_principals_provider_id"
        ),
        sa.CheckConstraint(
            "kind IN ('user', 'group')", name=op.f("ck_external_principals_kind_allowed")
        ),
    )
    op.create_index(
        "idx_external_principals_org_email", "external_principals", ["organization_id", "email"]
    )
    _create(
        "external_group_members",
        _parent("group_id", "external_principals"),
        _parent("member_id", "external_principals"),
        sa.UniqueConstraint("group_id", "member_id", name="uq_external_group_members_member"),
    )
    op.create_index("idx_external_group_members_member", "external_group_members", ["member_id"])
    op.create_index("idx_external_group_members_org", "external_group_members", ["organization_id"])
    _create(
        "external_item_access",
        _parent("connection_id", _CONNECTIONS),
        _parent("external_item_id", "external_items"),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("access_hash", sa.String(64), nullable=False),
        sa.UniqueConstraint("external_item_id", name="uq_external_item_access_item"),
        sa.CheckConstraint(
            "mode IN ('public_in_source', 'restricted', 'unknown')",
            name=op.f("ck_external_item_access_mode_allowed"),
        ),
    )
    op.create_index(
        "idx_external_item_access_connection", "external_item_access", ["connection_id", "mode"]
    )
    op.create_index("idx_external_item_access_org", "external_item_access", ["organization_id"])
    _create(
        "external_item_readers",
        _parent("external_item_id", "external_items"),
        _parent("principal_id", "external_principals"),
        sa.UniqueConstraint(
            "external_item_id", "principal_id", name="uq_external_item_readers_item"
        ),
    )
    op.create_index(
        "idx_external_item_readers_principal", "external_item_readers", ["principal_id"]
    )
    op.create_index("idx_external_item_readers_org", "external_item_readers", ["organization_id"])


def _policy_column() -> sa.Column:
    return sa.Column(
        "source_access_policy", sa.String(16), nullable=False, server_default="record_only"
    )


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        _create_tables()
        with op.batch_alter_table(_CONNECTIONS) as batch:
            batch.add_column(_policy_column())
            batch.create_check_constraint(op.f(_POLICY_CHECK), _POLICY_CONDITION)
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    _create_tables()
    for table in STRICT_TABLES:
        for statement in build_strict_policy_sql(table):
            op.execute(statement)
    op.add_column(_CONNECTIONS, _policy_column())
    op.execute(
        f"ALTER TABLE {_CONNECTIONS} ADD CONSTRAINT {_POLICY_CHECK} "
        f"CHECK ({_POLICY_CONDITION}) NOT VALID"
    )
    op.execute(f"ALTER TABLE {_CONNECTIONS} VALIDATE CONSTRAINT {_POLICY_CHECK}")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
    with op.batch_alter_table(_CONNECTIONS) as batch:
        batch.drop_constraint(op.f(_POLICY_CHECK), type_="check")
        batch.drop_column("source_access_policy")
    for table in reversed(STRICT_TABLES):
        op.drop_table(table)
