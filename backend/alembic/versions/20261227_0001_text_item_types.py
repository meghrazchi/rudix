"""Threads and records as synced item types (connector expansion, C0c)

Revision ID: 20261227_0001
Revises: 20261220_0010
Create Date: 2026-12-27 00:00:01.000000

Chat threads (Slack, Teams) and business records (Salesforce, HubSpot) become item types.

Data-safety notes:
- Two CHECK constraints are replaced by wider ones. Every existing row already satisfies them;
  they are added NOT VALID and then validated, so writes are blocked only briefly.
  ``lock_timeout = '5s'`` bounds the lock.

Rollback:
- ``downgrade`` restores the narrower constraints NOT VALID: threads and records that were
  synced meanwhile stay, and new ones are refused.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261227_0001"
down_revision: str | None = "20261220_0010"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_OLD = "'issue', 'wiki_page', 'cloud_file', 'folder', 'comment', 'attachment'"
_NEW = f"{_OLD}, 'thread', 'record'"
_ITEMS = ("external_items", "item_type IN ({types})")
_TOMBSTONES = (
    "external_item_tombstones",
    "item_type IS NULL OR item_type IN ({types})",
)


def _constraint_name(table: str) -> str:
    """The name in this database; the naming convention may have shortened it."""
    checks = sa.inspect(op.get_bind()).get_check_constraints(table)
    return next(str(check["name"]) for check in checks if "item_type" in check["sqltext"])


def _replace(types: str, *, validate: bool) -> None:
    postgresql = op.get_bind().dialect.name == "postgresql"
    if postgresql:
        op.execute("SET LOCAL lock_timeout = '5s'")
    for table, template in (_ITEMS, _TOMBSTONES):
        existing = _constraint_name(table)
        condition = template.format(types=types)
        if not postgresql:
            with op.batch_alter_table(table) as batch:
                batch.drop_constraint(op.f(existing), type_="check")
                batch.create_check_constraint(op.f(existing), condition)
            continue
        op.drop_constraint(op.f(existing), table, type_="check")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {existing} CHECK ({condition}) NOT VALID")
        if validate:
            op.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {existing}")


def upgrade() -> None:
    _replace(_NEW, validate=True)


def downgrade() -> None:
    _replace(_OLD, validate=False)
