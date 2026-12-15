"""Portability job kind and organization lifecycle state (1.7.0, R17-03)

Revision ID: 20261215_0001
Revises: 20261204_0002
Create Date: 2026-12-15 00:00:01.000000

Adds:

- ``workspace_portability_jobs``: ``kind`` (``metadata_v1`` or ``full``, server default
  ``metadata_v1`` so every existing row keeps its meaning), ``stage``, ``progress`` (JSON),
  ``archive_object_key``, ``archive_sha256``, ``format_version``, ``checkpoint`` (JSON),
  ``cancel_requested_at`` and ``target_organization_id`` (nullable foreign key to
  ``organizations``, ON DELETE SET NULL, indexed).
- ``organizations.lifecycle_state`` (``active``, ``importing``, ``import_failed``,
  ``read_only``), NOT NULL, server default ``active``, with a CHECK constraint.

Data-safety notes:
- Additive. On PostgreSQL 11+ a column with a constant default is added without a table
  rewrite; the CHECK constraint is added NOT VALID and then validated in the same transaction,
  so the table is locked for the validation scan. This is acceptable because ``organizations``
  is small (one row per tenant). Every statement runs after ``SET LOCAL lock_timeout``.
- Existing organizations are ``active`` and existing jobs are ``metadata_v1``; nothing
  changes behaviour until a 1.7.0 import or read-only switch writes another value.

Rollback:
- ``downgrade`` drops only the objects added here. Archive references, progress and the
  lifecycle state are lost; archives in object storage are removed by the retention task
  of the release that wrote them, or by hand.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20261215_0001"
down_revision: str | None = "20261204_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

JOBS = "workspace_portability_jobs"
ORGS = "organizations"
KIND_CHECK = "ck_workspace_portability_jobs_kind_allowed"
KIND_CONDITION = "kind IN ('metadata_v1', 'full')"
STATE_CHECK = "ck_organizations_lifecycle_state_allowed"
STATE_CONDITION = "lifecycle_state IN ('active', 'importing', 'import_failed', 'read_only')"
TARGET_FK = "fk_workspace_portability_jobs_target_organization_id_organizations"
TARGET_INDEX = "idx_workspace_portability_jobs_target_org"
JOB_COLUMNS = (
    "stage",
    "progress",
    "archive_object_key",
    "archive_sha256",
    "format_version",
    "checkpoint",
    "cancel_requested_at",
    "target_organization_id",
)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _job_columns() -> list[sa.Column]:
    return [
        sa.Column("kind", sa.String(16), nullable=False, server_default=sa.text("'metadata_v1'")),
        sa.Column("stage", sa.String(48), nullable=True),
        sa.Column("progress", sa.JSON(), nullable=True),
        sa.Column("archive_object_key", sa.String(512), nullable=True),
        sa.Column("archive_sha256", sa.String(64), nullable=True),
        sa.Column("format_version", sa.String(16), nullable=True),
        sa.Column("checkpoint", sa.JSON(), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("target_organization_id", sa.Uuid(as_uuid=True), nullable=True),
    ]


def _state_column() -> sa.Column:
    return sa.Column(
        "lifecycle_state", sa.String(16), nullable=False, server_default=sa.text("'active'")
    )


def upgrade() -> None:
    if not _is_postgresql():
        with op.batch_alter_table(JOBS) as batch:
            for column in _job_columns():
                batch.add_column(column)
            batch.create_check_constraint(op.f(KIND_CHECK), KIND_CONDITION)
            batch.create_foreign_key(
                op.f(TARGET_FK), ORGS, ["target_organization_id"], ["id"], ondelete="SET NULL"
            )
            batch.create_index(TARGET_INDEX, ["target_organization_id"])
        with op.batch_alter_table(ORGS) as batch:
            batch.add_column(_state_column())
            batch.create_check_constraint(op.f(STATE_CHECK), STATE_CONDITION)
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    for column in _job_columns():
        op.add_column(JOBS, column)
    op.execute(f"ALTER TABLE {JOBS} ADD CONSTRAINT {KIND_CHECK} CHECK ({KIND_CONDITION}) NOT VALID")
    op.execute(f"ALTER TABLE {JOBS} VALIDATE CONSTRAINT {KIND_CHECK}")
    op.create_foreign_key(
        op.f(TARGET_FK), JOBS, ORGS, ["target_organization_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index(TARGET_INDEX, JOBS, ["target_organization_id"])
    op.add_column(ORGS, _state_column())
    op.execute(
        f"ALTER TABLE {ORGS} ADD CONSTRAINT {STATE_CHECK} CHECK ({STATE_CONDITION}) NOT VALID"
    )
    op.execute(f"ALTER TABLE {ORGS} VALIDATE CONSTRAINT {STATE_CHECK}")


def downgrade() -> None:
    if not _is_postgresql():
        with op.batch_alter_table(ORGS) as batch:
            batch.drop_constraint(op.f(STATE_CHECK), type_="check")
            batch.drop_column("lifecycle_state")
        with op.batch_alter_table(JOBS) as batch:
            batch.drop_index(TARGET_INDEX)
            batch.drop_constraint(op.f(TARGET_FK), type_="foreignkey")
            batch.drop_constraint(op.f(KIND_CHECK), type_="check")
            for name in reversed(JOB_COLUMNS):
                batch.drop_column(name)
            batch.drop_column("kind")
        return
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint(op.f(STATE_CHECK), ORGS, type_="check")
    op.drop_column(ORGS, "lifecycle_state")
    op.drop_index(TARGET_INDEX, table_name=JOBS)
    op.drop_constraint(op.f(TARGET_FK), JOBS, type_="foreignkey")
    op.drop_constraint(op.f(KIND_CHECK), JOBS, type_="check")
    for name in reversed(JOB_COLUMNS):
        op.drop_column(JOBS, name)
    op.drop_column(JOBS, "kind")
