"""References from one document's text to another document (1.4.0, R14-05).

One row per (source document, target document, mention). ``status`` says what the row is:

- ``resolved``: one document matched exactly; it becomes a ``REFERENCES`` edge;
- ``pending``: the mention matched several documents (or only loosely); a candidate with low
  confidence that the graph does not traverse until an admin approves it;
- ``approved``: an admin confirmed it (the optional utility pass writes ``resolved`` with kind ``utility``); it becomes an edge;
- ``rejected``: an admin refused it; later scans keep it out.

``mention_hash`` is a SHA-256 of the normalized mention, so a mention is identified without
keeping more text than ``anchor`` (at most 200 characters of the matched title, file name,
identifier or link). No chunk text is stored here.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class ReferenceStatus(StrEnum):
    resolved = "resolved"
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class ReferenceMatchKind(StrEnum):
    url = "url"
    filename = "filename"
    exact_title = "exact_title"
    normalized_title = "normalized_title"
    identifier = "identifier"
    utility = "utility"


class ReferenceIntent(StrEnum):
    replaces = "replaces"
    replaced_by = "replaced_by"
    amends = "amends"


_STATUSES = ", ".join(repr(s.value) for s in ReferenceStatus)
_KINDS = ", ".join(repr(k.value) for k in ReferenceMatchKind)


class DocumentReference(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_references"
    __table_args__ = (
        UniqueConstraint(
            "source_document_id",
            "target_document_id",
            "mention_hash",
            name="uq_document_references_mention",
        ),
        CheckConstraint(f"status IN ({_STATUSES})", name="document_references_status_allowed"),
        CheckConstraint(f"match_kind IN ({_KINDS})", name="document_references_kind_allowed"),
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="document_references_confidence_range"
        ),
        CheckConstraint(
            "page_number IS NULL OR page_number >= 1", name="document_references_page_positive"
        ),
        Index("idx_document_references_org_status", "organization_id", "status", "created_at"),
        Index("idx_document_references_source", "source_document_id"),
        Index("idx_document_references_target", "target_document_id"),
        Index("idx_document_references_reviewer", "reviewer_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    source_document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    target_document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    match_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    mention_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    anchor: Mapped[str | None] = mapped_column(String(200), nullable=True)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The chunk the mention was found in; no foreign key (reindexing replaces chunks).
    chunk_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    # What the text says about the target: ``ReferenceIntent``, or NULL for a plain mention.
    intent: Mapped[str | None] = mapped_column(String(16), nullable=True)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=ReferenceStatus.resolved.value
    )
    reviewer_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
