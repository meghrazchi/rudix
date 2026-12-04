"""Per-organization embedding index generations (1.1.0, R11-08).

An organization that chooses its own embedding provider and model gets its own index
generation: a ``building`` row while its documents are re-embedded, then ``active``. The
previous generation (or the platform index, when the organization had none) keeps serving
queries until the new one is complete, then it is ``retired`` and its points are purged
after ``ORG_EMBEDDING_RETIRE_GRACE_SECONDS``.

Organizations without a row use the platform index (``vector_index_generations``) exactly
as before. Both tables are tenant tables under the strict row-level security policy.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import UUIDPrimaryKeyMixin

ORG_EMBEDDING_GENERATION_STATES: tuple[str, ...] = (
    "building",
    "active",
    "retired",
    "dropped",
    "failed",
)


class OrgEmbeddingGeneration(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "org_embedding_generations"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "generation", name="uq_org_embedding_generations_org_generation"
        ),
        CheckConstraint(
            "state IN ('building', 'active', 'retired', 'dropped', 'failed')",
            name="state_allowed",
        ),
        CheckConstraint("vector_size >= 1", name="vector_size_positive"),
        Index("idx_org_embedding_generations_org", "organization_id", "state"),
        Index("idx_org_embedding_generations_requested_by", "requested_by_id"),
        # At most one building and one active generation per organization.
        Index(
            "uq_org_embedding_generations_one_building",
            "organization_id",
            unique=True,
            postgresql_where=text("state = 'building'"),
            sqlite_where=text("state = 'building'"),
        ),
        Index(
            "uq_org_embedding_generations_one_active",
            "organization_id",
            unique=True,
            postgresql_where=text("state = 'active'"),
            sqlite_where=text("state = 'active'"),
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    embedding_provider: Mapped[str] = mapped_column(String(32), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(128), nullable=False)
    vector_size: Mapped[int] = mapped_column(Integer, nullable=False)
    collection_name: Mapped[str] = mapped_column(String(128), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="building", server_default="building"
    )
    documents_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    documents_done: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Set on the generation that replaced the platform index: the organization's points in
    # the platform collections are purged after this time.
    platform_purge_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Set when the generation is retired or fails: its points are purged after this time.
    retire_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class OrgEmbeddingGenerationDocument(UUIDPrimaryKeyMixin, Base):
    """A document the organization's generation already holds (build progress)."""

    __tablename__ = "org_embedding_generation_documents"
    __table_args__ = (
        UniqueConstraint(
            "generation_id",
            "document_id",
            name="uq_org_embedding_generation_documents_generation_document",
        ),
        Index("idx_org_embedding_generation_documents_org", "organization_id", "generation_id"),
        Index("idx_org_embedding_generation_documents_document", "document_id"),
    )

    generation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("org_embedding_generations.id", ondelete="CASCADE"),
        nullable=False,
    )
    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    point_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    indexed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
