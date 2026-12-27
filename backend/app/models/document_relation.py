"""Relations between documents, and the keys that find them.

``document_relations`` holds one row per relation between two documents of an organization
(the types with a document at both ends). It is derived data: a relation sync writes the
difference between what the builders find and what is stored, so it can be rebuilt at any time.
``id`` is the deterministic relation id (organization, type and endpoints).

``document_link_keys`` is an index for the builders: what a document is called (``name``) and
what its text names (``mention``), as SHA-256 of the normalized text. A name looks up the
documents that mention it and the other way round, so a relation does not depend on which of
the two was uploaded first. ``label`` is only set for identifiers such as "PO-4711".
"""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class LinkRole(StrEnum):
    name = "name"
    mention = "mention"


class LinkKind(StrEnum):
    document_title = "title"
    family = "family"
    filename = "filename"
    identifier = "identifier"
    # The first two words of a title (names only): finds titles written in plain prose.
    title_start = "start"
    url = "url"


class StoredDocumentRelation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_relations"
    __table_args__ = (
        CheckConstraint(
            "confidence >= 0 AND confidence <= 1", name="document_relations_confidence_range"
        ),
        CheckConstraint(
            "from_document_id <> to_document_id", name="document_relations_two_documents"
        ),
        Index("idx_document_relations_from", "from_document_id"),
        Index("idx_document_relations_to", "to_document_id"),
        Index("idx_document_relations_org_type", "organization_id", "relation_type"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    relation_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    to_document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    properties_json: Mapped[dict] = mapped_column("properties", JSON, nullable=False, default=dict)


class DocumentLinkKey(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_link_keys"
    __table_args__ = (
        UniqueConstraint("document_id", "role", "kind", "key_hash", name="uq_document_link_keys"),
        CheckConstraint("role IN ('name', 'mention')", name="document_link_keys_role_allowed"),
        CheckConstraint(
            "kind IN ('title', 'family', 'filename', 'identifier', 'url', 'start')",
            name="document_link_keys_kind_allowed",
        ),
        Index("idx_document_link_keys_lookup", "organization_id", "key_hash", "role"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(8), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str | None] = mapped_column(String(64), nullable=True)
