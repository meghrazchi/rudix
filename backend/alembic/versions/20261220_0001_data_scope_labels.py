"""data scope labels, assignments and metadata rules (1.9.0, R19-01)

Revision ID: 20261220_0001
Revises: 20261215_0002
Create Date: 2026-12-20 00:00:01.000000

Adds three empty tables:

- ``data_scope_labels``: one value of one scope type (customer, department, project, region or
  an organization-defined type).
- ``data_scope_assignments``: a label on a collection or on a connector source (exactly one).
- ``data_scope_metadata_rules``: a label derived from a metadata field value.

Data-safety notes:
- Additive: new empty tables only, no existing column or row changes. The foreign keys take a
  brief lock on the referenced tables, bounded by ``SET LOCAL lock_timeout = '5s'``.
- The tables get the strict tenant policy of ``app.db.rls`` from a literal list
  (``tests/test_rls_coverage.py`` checks it). ``deploy/sql/force_rls.sql`` was re-rendered.

Rollback:
- ``downgrade`` drops the policies and the tables. Labels and assignments are lost; no other
  feature reads them.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261220_0001"
down_revision: str | None = "20261215_0002"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "data_scope_labels",
    "data_scope_assignments",
    "data_scope_metadata_rules",
)

_UUID = sa.Uuid(as_uuid=True)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _id() -> sa.Column:
    return sa.Column("id", _UUID, primary_key=True)


def _fk(name: str, target: str, *, ondelete: str = "CASCADE", nullable: bool = False) -> sa.Column:
    return sa.Column(name, _UUID, sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def _timestamps() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )


def _create_labels() -> None:
    op.create_table(
        "data_scope_labels",
        _id(),
        _fk("organization_id", "organizations.id"),
        sa.Column("scope_type", sa.String(64), nullable=False),
        sa.Column("scope_value", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _fk("created_by_id", "users.id", ondelete="SET NULL", nullable=True),
        *_timestamps(),
        sa.UniqueConstraint(
            "organization_id", "scope_type", "scope_value", name="uq_data_scope_labels_value"
        ),
        sa.CheckConstraint(
            "length(trim(scope_type)) >= 1", name="data_scope_labels_type_not_blank"
        ),
        sa.CheckConstraint(
            "length(trim(scope_value)) >= 1", name="data_scope_labels_value_not_blank"
        ),
        sa.Index("idx_data_scope_labels_org_created", "organization_id", "created_at", "id"),
        sa.Index("idx_data_scope_labels_created_by", "created_by_id"),
    )


def _create_assignments() -> None:
    op.create_table(
        "data_scope_assignments",
        _id(),
        _fk("organization_id", "organizations.id"),
        _fk("label_id", "data_scope_labels.id"),
        _fk("collection_id", "collections.id", nullable=True),
        _fk("external_source_id", "external_sources.id", nullable=True),
        _fk("created_by_id", "users.id", ondelete="SET NULL", nullable=True),
        *_timestamps(),
        sa.CheckConstraint(
            "(collection_id IS NULL) <> (external_source_id IS NULL)",
            name="data_scope_assignments_one_target",
        ),
        sa.UniqueConstraint(
            "collection_id", "label_id", name="uq_data_scope_assignments_collection"
        ),
        sa.UniqueConstraint(
            "external_source_id", "label_id", name="uq_data_scope_assignments_source"
        ),
        sa.Index("idx_data_scope_assignments_org", "organization_id"),
        sa.Index("idx_data_scope_assignments_label", "label_id"),
        sa.Index("idx_data_scope_assignments_created_by", "created_by_id"),
    )


def _create_metadata_rules() -> None:
    op.create_table(
        "data_scope_metadata_rules",
        _id(),
        _fk("organization_id", "organizations.id"),
        _fk("label_id", "data_scope_labels.id"),
        _fk("field_id", "metadata_fields.id"),
        sa.Column("match_value", sa.String(255), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint(
            "field_id", "match_value", "label_id", name="uq_data_scope_metadata_rules_match"
        ),
        sa.CheckConstraint(
            "length(trim(match_value)) >= 1", name="data_scope_metadata_rules_value_not_blank"
        ),
        sa.Index("idx_data_scope_metadata_rules_org", "organization_id"),
        sa.Index("idx_data_scope_metadata_rules_label", "label_id"),
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_labels()
    _create_assignments()
    _create_metadata_rules()
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(sa.text(statement))


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        for table in STRICT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
    for table in reversed(STRICT_TABLES):
        op.drop_table(table)
