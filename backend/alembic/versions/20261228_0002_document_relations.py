"""Relations between documents in PostgreSQL

Revision ID: 20261228_0002
Revises: 20261228_0001
Create Date: 2026-12-28 00:00:01.000000

Adds ``document_relations`` (one row per relation between two documents),
``document_link_keys`` (what a document is called and what it names, as hashes) and
``document_references.intent`` (what the text says about the named document: it replaces it,
is replaced by it, or amends it).

Data-safety notes:
- Additive: two empty tables and one nullable column without a default (no rewrite; added
  after ``SET LOCAL lock_timeout = '5s'``).
- Both tables are derived data. Documents indexed before are filled in by the periodic
  repair task (``documents.graph_relations_repair``); no operator step is needed.
- Both tables get the strict tenant policy of ``app.db.rls`` from a literal list, and
  ``deploy/sql/force_rls.sql`` was re-rendered to include them.

Rollback: ``downgrade`` drops the policies, the tables and the column. Nothing that cannot be
computed again is lost.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261228_0002"
down_revision: str | None = "20261228_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("document_relations", "document_link_keys")


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _reference(name: str, target: str) -> sa.Column:
    return sa.Column(
        name,
        sa.Uuid(as_uuid=True),
        sa.ForeignKey(f"{target}.id", ondelete="CASCADE"),
        nullable=False,
    )


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)
        for name in ("created_at", "updated_at")
    ]


def _create_relations() -> None:
    op.create_table(
        "document_relations",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        _reference("organization_id", "organizations"),
        sa.Column("relation_type", sa.String(length=32), nullable=False),
        _reference("from_document_id", "documents"),
        _reference("to_document_id", "documents"),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("properties", sa.JSON(), nullable=False),
        *_timestamps(),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="document_relations_confidence_range"
        ),
        sa.CheckConstraint(
            "from_document_id <> to_document_id", name="document_relations_two_documents"
        ),
    )
    op.create_index("idx_document_relations_from", "document_relations", ["from_document_id"])
    op.create_index("idx_document_relations_to", "document_relations", ["to_document_id"])
    op.create_index(
        "idx_document_relations_org_type",
        "document_relations",
        ["organization_id", "relation_type"],
    )


def _create_link_keys() -> None:
    op.create_table(
        "document_link_keys",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        _reference("organization_id", "organizations"),
        _reference("document_id", "documents"),
        sa.Column("role", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint(
            "document_id", "role", "kind", "key_hash", name="uq_document_link_keys"
        ),
        sa.CheckConstraint("role IN ('name', 'mention')", name="document_link_keys_role_allowed"),
        sa.CheckConstraint(
            "kind IN ('title', 'family', 'filename', 'identifier', 'url', 'start')",
            name="document_link_keys_kind_allowed",
        ),
    )
    op.create_index(
        "idx_document_link_keys_lookup",
        "document_link_keys",
        ["organization_id", "key_hash", "role"],
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("document_references", sa.Column("intent", sa.String(length=16), nullable=True))
    _create_relations()
    _create_link_keys()
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        for table in STRICT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
    op.drop_table("document_link_keys")
    op.drop_table("document_relations")
    op.drop_column("document_references", "intent")
