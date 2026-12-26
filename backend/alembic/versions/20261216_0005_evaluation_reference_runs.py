"""Reference run of an evaluation dataset (1.8.0, R18-07)

Revision ID: 20261216_0005
Revises: 20261216_0004
Create Date: 2026-12-16 00:00:05.000000

Adds one new, empty table, ``evaluation_reference_runs``: at most one row per dataset, naming
the run new runs are compared with.

Data-safety notes:
- Additive: a new table only, so no lock on existing tables beyond the foreign key checks of an
  empty table. Statements run after ``SET LOCAL lock_timeout = '5s'``.
- Strict tenant policy from a literal list (checked against
  ``RLS_STRICT_TABLES_1_8_0_REFERENCE``); ``deploy/sql/force_rls.sql`` was re-rendered.

Rollback:
- ``downgrade`` drops the policy and the table; the pins are lost, the runs are untouched.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261216_0005"
down_revision: str | None = "20261216_0004"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("evaluation_reference_runs",)
_UUID = sa.Uuid(as_uuid=True)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _reference(column: str, target: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        column,
        _UUID,
        sa.ForeignKey(target, ondelete="SET NULL" if nullable else "CASCADE"),
        nullable=nullable,
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "evaluation_reference_runs",
        sa.Column("id", _UUID, primary_key=True),
        _reference("organization_id", "organizations.id"),
        _reference("evaluation_set_id", "evaluation_sets.id"),
        _reference("run_id", "evaluation_runs.id"),
        _reference("pinned_by_id", "users.id", nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "organization_id", "evaluation_set_id", name="uq_evaluation_reference_runs_set"
        ),
    )
    op.create_index("idx_evaluation_reference_runs_run", "evaluation_reference_runs", ["run_id"])
    op.create_index(
        "idx_evaluation_reference_runs_set", "evaluation_reference_runs", ["evaluation_set_id"]
    )
    op.create_index(
        "idx_evaluation_reference_runs_pinned_by", "evaluation_reference_runs", ["pinned_by_id"]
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
    op.drop_index(
        "idx_evaluation_reference_runs_pinned_by", table_name="evaluation_reference_runs"
    )
    op.drop_index("idx_evaluation_reference_runs_set", table_name="evaluation_reference_runs")
    op.drop_index("idx_evaluation_reference_runs_run", table_name="evaluation_reference_runs")
    op.drop_table("evaluation_reference_runs")
