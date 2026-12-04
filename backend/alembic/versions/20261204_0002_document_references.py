"""References found in document text (1.4.0, R14-05)

Revision ID: 20261204_0002
Revises: 20261204_0001
Create Date: 2026-12-04 00:00:02.000000

Adds:

- ``document_references``: one row per (source document, target document, mention) found by
  the references builder: a link, file name, title or identifier in a document that names
  another document of the same organization. ``status`` is ``resolved`` (one exact match),
  ``pending`` (ambiguous or loose, kept as a candidate), ``approved`` or ``rejected`` (an
  admin's decision). Only a short ``anchor`` (at most 200 characters) is stored, never text.
- ``documents.reference_links`` (JSON, nullable): the hyperlinks of a PDF or DOCX file,
  normalized and capped, written at extraction.

Data-safety notes:
- Additive: one new empty table and one nullable column without a default (metadata only on
  PostgreSQL, no rewrite, added after ``SET LOCAL lock_timeout = '5s'``). Existing documents
  keep NULL links until they are extracted again; the references builder then finds only
  the title, file name and identifier mentions in their text.
- ``document_references`` gets the strict tenant policy of ``app.db.rls`` from a literal list
  (``tests/test_rls_coverage.py`` checks it against ``RLS_STRICT_TABLES_1_4_0``).
  ``deploy/sql/force_rls.sql`` was re-rendered to include it.

Rollback:
- ``downgrade`` drops the policy, the table and the column. Review decisions (approved and
  rejected candidates) and stored links are lost; the next sync re-detects the references,
  and the graph edges stay until the next sync or the R14-10 backfill removes them.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261204_0002"
down_revision: str | None = "20261204_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = ("document_references",)
TABLE = "document_references"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _create_table() -> None:
    uuid = sa.Uuid(as_uuid=True)
    op.create_table(
        TABLE,
        sa.Column("id", uuid, primary_key=True),
        sa.Column(
            "organization_id",
            uuid,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_document_id",
            uuid,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_document_id",
            uuid,
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("match_kind", sa.String(length=24), nullable=False),
        sa.Column("mention_hash", sa.String(length=64), nullable=False),
        sa.Column("anchor", sa.String(length=200), nullable=True),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("chunk_id", uuid, nullable=True),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("candidate_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="resolved"),
        sa.Column(
            "reviewer_id", uuid, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint(
            "source_document_id",
            "target_document_id",
            "mention_hash",
            name="uq_document_references_mention",
        ),
        sa.CheckConstraint(
            "status IN ('resolved', 'pending', 'approved', 'rejected')",
            name="document_references_status_allowed",
        ),
        sa.CheckConstraint(
            "match_kind IN ('url', 'filename', 'exact_title', 'normalized_title', 'identifier', "
            "'utility')",
            name="document_references_kind_allowed",
        ),
        sa.CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="document_references_confidence_range"
        ),
        sa.CheckConstraint(
            "page_number IS NULL OR page_number >= 1", name="document_references_page_positive"
        ),
    )
    op.create_index(
        "idx_document_references_org_status", TABLE, ["organization_id", "status", "created_at"]
    )
    op.create_index("idx_document_references_source", TABLE, ["source_document_id"])
    op.create_index("idx_document_references_target", TABLE, ["target_document_id"])
    op.create_index("idx_document_references_reviewer", TABLE, ["reviewer_id"])


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("documents", sa.Column("reference_links", sa.JSON(), nullable=True))
    _create_table()
    if _is_postgresql():
        for table in STRICT_TABLES:
            for statement in build_strict_policy_sql(table):
                op.execute(statement)


def downgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
        for table in STRICT_TABLES:
            op.execute(f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {table}")
    op.drop_index("idx_document_references_reviewer", table_name=TABLE)
    op.drop_index("idx_document_references_target", table_name=TABLE)
    op.drop_index("idx_document_references_source", table_name=TABLE)
    op.drop_index("idx_document_references_org_status", table_name=TABLE)
    op.drop_table(TABLE)
    with op.batch_alter_table("documents") as batch:
        batch.drop_column("reference_links")
