"""Evaluation schedules (1.8.0, R18-11)

Revision ID: 20261216_0006
Revises: 20261216_0005
Create Date: 2026-12-16 00:00:06.000000

Adds one new, empty table, ``evaluation_schedules``: recurring runs of a dataset.

Data-safety notes:
- Additive: a new table only, so no lock on existing tables beyond the foreign key checks of an
  empty table. Statements run after ``SET LOCAL lock_timeout = '5s'``.
- Strict tenant policy from a literal list (checked against
  ``RLS_STRICT_TABLES_1_8_0_SCHEDULE``); ``deploy/sql/force_rls.sql`` was re-rendered.

Rollback:
- ``downgrade`` drops the policy and the table; the schedules are lost, the runs are untouched.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261216_0006"
down_revision: str | None = "20261216_0005"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("evaluation_schedules",)
_UUID = sa.Uuid(as_uuid=True)
_INDEXES: tuple[tuple[str, list[str]], ...] = (
    ("idx_evaluation_schedules_due", ["enabled", "next_run_at"]),
    ("idx_evaluation_schedules_org", ["organization_id", "id"]),
    ("idx_evaluation_schedules_set", ["evaluation_set_id"]),
    ("idx_evaluation_schedules_owner", ["owner_id"]),
    ("idx_evaluation_schedules_notify", ["notify_run_id"]),
    ("idx_evaluation_schedules_last_run", ["last_run_id"]),
)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _reference(column: str, target: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        column,
        _UUID,
        sa.ForeignKey(target, ondelete="SET NULL" if nullable else "CASCADE"),
        nullable=nullable,
    )


def _time(column: str, *, default: bool = False) -> sa.Column:
    return sa.Column(
        column,
        sa.DateTime(timezone=True),
        server_default=sa.func.now() if default else None,
        nullable=not default,
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "evaluation_schedules",
        sa.Column("id", _UUID, primary_key=True),
        _reference("organization_id", "organizations.id"),
        _reference("evaluation_set_id", "evaluation_sets.id"),
        _reference("owner_id", "users.id", nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("cron", sa.String(100), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False, server_default="UTC"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("disabled_reason", sa.String(64), nullable=True),
        _time("next_run_at"),
        _time("last_run_at"),
        _reference("last_run_id", "evaluation_runs.id", nullable=True),
        sa.Column("last_error_code", sa.String(64), nullable=True),
        _reference("notify_run_id", "evaluation_runs.id", nullable=True),
        _time("created_at", default=True),
        _time("updated_at", default=True),
    )
    for name, columns in _INDEXES:
        op.create_index(name, "evaluation_schedules", columns)
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        for table in STRICT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
    for name, _ in _INDEXES:
        op.drop_index(name, table_name="evaluation_schedules")
    op.drop_table("evaluation_schedules")
