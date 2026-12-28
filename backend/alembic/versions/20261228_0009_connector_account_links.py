"""Link a member to their own account at a connected source

Revision ID: 20261228_0009
Revises: 20261228_0008
Create Date: 2026-12-28 00:00:09.000000

Adds ``connector_account_links``: which account of a connected source belongs to which member,
proven by signing in at the source.

Data-safety notes:
- Additive: one new, empty table with the strict tenant policy. No existing row is read or
  changed. ``lock_timeout = '5s'`` bounds the locks that the foreign keys take on their targets.
- Nobody gains or loses access through this migration: a link is only made by a member's own
  sign-in at the source.

Rollback:
- ``downgrade`` drops the table. Members then see only what they can read by a verified email
  address, so access gets NARROWER, never wider. After a new upgrade people link again.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import build_strict_policy_sql

revision: str = "20261228_0009"
down_revision: str | None = "20261228_0008"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("connector_account_links",)
_LINKS = "connector_account_links"
_UUID = sa.Uuid(as_uuid=True)
_TIME = sa.DateTime(timezone=True)


def _parent(name: str, target: str) -> sa.Column:
    return sa.Column(name, _UUID, sa.ForeignKey(f"{target}.id", ondelete="CASCADE"), nullable=False)


def _create_table() -> None:
    op.create_table(
        _LINKS,
        sa.Column("id", _UUID, primary_key=True),
        _parent("organization_id", "organizations"),
        _parent("connection_id", "connector_connections"),
        _parent("user_id", "users"),
        sa.Column("provider_user_id", sa.String(255), nullable=False),
        sa.Column("linked_at", _TIME, nullable=False),
        sa.Column("created_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", _TIME, server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("connection_id", "user_id", name="uq_connector_account_links_user"),
        sa.UniqueConstraint(
            "connection_id", "provider_user_id", name="uq_connector_account_links_account"
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["organization_members.organization_id", "organization_members.user_id"],
            name="fk_connector_account_links_member",
            ondelete="CASCADE",
        ),
    )
    op.create_index("idx_connector_account_links_member", _LINKS, ["organization_id", "user_id"])
    op.create_index("idx_connector_account_links_user", _LINKS, ["user_id"])


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        _create_table()
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    _create_table()
    for table in STRICT_TABLES:
        for statement in build_strict_policy_sql(table):
            op.execute(statement)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table(_LINKS)
