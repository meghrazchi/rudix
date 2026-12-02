"""Per-organization embedding index generations (1.1.0, R11-08)

Revision ID: 20261202_0001
Revises: 20261201_0001
Create Date: 2026-12-02 00:00:01.000000

Adds:

- ``org_embedding_generations``: an organization's own embedding provider, model, vector
  size, and Qdrant collection, with its lifecycle state (``building``, ``active``,
  ``retired``, ``dropped``, ``failed``). Partial unique indexes allow one building and one
  active generation per organization.
- ``org_embedding_generation_documents``: the documents a generation already holds, so a
  re-embed job resumes where it stopped and never embeds a document twice.

Data-safety notes:
- Additive: two new empty tables. Organizations without a row keep using the platform index
  exactly as before. Statements run after ``SET LOCAL lock_timeout = '5s'``.
- Both tables get the strict tenant policy of ``app.db.rls`` from a literal list
  (``tests/test_rls_coverage.py`` checks it against ``RLS_STRICT_TABLES_1_1_0``).
  ``deploy/sql/force_rls.sql`` was re-rendered to include them.

Rollback:
- ``downgrade`` drops the policies and both tables. An organization that had switched its
  embedding model loses the record of it: its documents must be reindexed on the platform
  model (``documents.reindex`` per document, or the organization reindex) because their
  points were purged from the platform collection when the switch completed. The Qdrant
  collections named ``{QDRANT_COLLECTION}_org_*`` are not touched; delete them by hand.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from app.db.rls import TENANT_RLS_POLICY_NAME, build_strict_policy_sql

revision: str = "20261202_0001"
down_revision: str | None = "20261201_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

STRICT_TABLES: tuple[str, ...] = (
    "org_embedding_generations",
    "org_embedding_generation_documents",
)
STATES = "'building', 'active', 'retired', 'dropped', 'failed'"


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _uuid_fk(name: str, target: str, *, nullable: bool, ondelete: str) -> sa.Column:
    return sa.Column(
        name, sa.Uuid(as_uuid=True), sa.ForeignKey(target, ondelete=ondelete), nullable=nullable
    )


def _timestamp(name: str, *, nullable: bool) -> sa.Column:
    if nullable:
        return sa.Column(name, sa.DateTime(timezone=True), nullable=True)
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _create_generations() -> None:
    op.create_table(
        "org_embedding_generations",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        _uuid_fk("organization_id", "organizations.id", nullable=False, ondelete="CASCADE"),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("embedding_provider", sa.String(length=32), nullable=False),
        sa.Column("embedding_model", sa.String(length=128), nullable=False),
        sa.Column("vector_size", sa.Integer(), nullable=False),
        sa.Column("collection_name", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False, server_default="building"),
        sa.Column("documents_total", sa.Integer(), nullable=True),
        sa.Column("documents_done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        _uuid_fk("requested_by_id", "users.id", nullable=True, ondelete="SET NULL"),
        _timestamp("platform_purge_after", nullable=True),
        _timestamp("retire_after", nullable=True),
        _timestamp("created_at", nullable=False),
        _timestamp("activated_at", nullable=True),
        _timestamp("updated_at", nullable=False),
        sa.UniqueConstraint(
            "organization_id", "generation", name="uq_org_embedding_generations_org_generation"
        ),
        sa.CheckConstraint(f"state IN ({STATES})", name="state_allowed"),
        sa.CheckConstraint("vector_size >= 1", name="vector_size_positive"),
    )
    op.create_index(
        "idx_org_embedding_generations_org",
        "org_embedding_generations",
        ["organization_id", "state"],
    )
    op.create_index(
        "idx_org_embedding_generations_requested_by",
        "org_embedding_generations",
        ["requested_by_id"],
    )
    for state in ("building", "active"):
        op.create_index(
            f"uq_org_embedding_generations_one_{state}",
            "org_embedding_generations",
            ["organization_id"],
            unique=True,
            postgresql_where=sa.text(f"state = '{state}'"),
            sqlite_where=sa.text(f"state = '{state}'"),
        )


def _create_documents() -> None:
    op.create_table(
        "org_embedding_generation_documents",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        _uuid_fk(
            "generation_id", "org_embedding_generations.id", nullable=False, ondelete="CASCADE"
        ),
        _uuid_fk("organization_id", "organizations.id", nullable=False, ondelete="CASCADE"),
        _uuid_fk("document_id", "documents.id", nullable=False, ondelete="CASCADE"),
        sa.Column("point_count", sa.Integer(), nullable=False, server_default="0"),
        _timestamp("indexed_at", nullable=False),
        sa.UniqueConstraint(
            "generation_id",
            "document_id",
            name="uq_org_embedding_generation_documents_generation_document",
        ),
    )
    op.create_index(
        "idx_org_embedding_generation_documents_org",
        "org_embedding_generation_documents",
        ["organization_id", "generation_id"],
    )
    op.create_index(
        "idx_org_embedding_generation_documents_document",
        "org_embedding_generation_documents",
        ["document_id"],
    )


def upgrade() -> None:
    if _is_postgresql():
        op.execute("SET LOCAL lock_timeout = '5s'")
    _create_generations()
    _create_documents()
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
        "idx_org_embedding_generation_documents_document",
        table_name="org_embedding_generation_documents",
    )
    op.drop_index(
        "idx_org_embedding_generation_documents_org",
        table_name="org_embedding_generation_documents",
    )
    op.drop_table("org_embedding_generation_documents")
    for state in ("building", "active"):
        op.drop_index(
            f"uq_org_embedding_generations_one_{state}", table_name="org_embedding_generations"
        )
    op.drop_index(
        "idx_org_embedding_generations_requested_by", table_name="org_embedding_generations"
    )
    op.drop_index("idx_org_embedding_generations_org", table_name="org_embedding_generations")
    op.drop_table("org_embedding_generations")
