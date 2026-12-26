"""Data scope labels: whose data a collection, connector source, or document is (R19-01, D23).

A label is one value of one scope type (``customer`` = ``acme``). It is assigned to
collections and connector sources, or derived from a metadata field value by a rule. The
labels of a document are the union of all three, resolved in PostgreSQL when activity is
evaluated (``app/domains/ai_security/services/scope_resolver.py``); nothing is copied to
Qdrant.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin

# Suggested types. An organization may define its own (same character rules, see the schema).
BUILTIN_SCOPE_TYPES: tuple[str, ...] = ("customer", "department", "project", "region")


class DataScopeLabel(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "data_scope_labels"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "scope_type", "scope_value", name="uq_data_scope_labels_value"
        ),
        CheckConstraint("length(trim(scope_type)) >= 1", name="data_scope_labels_type_not_blank"),
        CheckConstraint("length(trim(scope_value)) >= 1", name="data_scope_labels_value_not_blank"),
        Index("idx_data_scope_labels_org_created", "organization_id", "created_at", "id"),
        Index("idx_data_scope_labels_created_by", "created_by_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    scope_type: Mapped[str] = mapped_column(String(64), nullable=False)
    scope_value: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class DataScopeAssignment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One label on one collection or one connector source (exactly one target)."""

    __tablename__ = "data_scope_assignments"
    __table_args__ = (
        CheckConstraint(
            "(collection_id IS NULL) <> (external_source_id IS NULL)",
            name="data_scope_assignments_one_target",
        ),
        UniqueConstraint("collection_id", "label_id", name="uq_data_scope_assignments_collection"),
        UniqueConstraint("external_source_id", "label_id", name="uq_data_scope_assignments_source"),
        Index("idx_data_scope_assignments_org", "organization_id"),
        Index("idx_data_scope_assignments_label", "label_id"),
        Index("idx_data_scope_assignments_created_by", "created_by_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    label_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("data_scope_labels.id", ondelete="CASCADE"),
        nullable=False,
    )
    collection_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("collections.id", ondelete="CASCADE"),
        nullable=True,
    )
    external_source_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("external_sources.id", ondelete="CASCADE"),
        nullable=True,
    )
    created_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class DataScopeMetadataRule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Documents whose metadata field ``field_id`` equals ``match_value`` carry the label."""

    __tablename__ = "data_scope_metadata_rules"
    __table_args__ = (
        UniqueConstraint(
            "field_id", "match_value", "label_id", name="uq_data_scope_metadata_rules_match"
        ),
        CheckConstraint(
            "length(trim(match_value)) >= 1", name="data_scope_metadata_rules_value_not_blank"
        ),
        Index("idx_data_scope_metadata_rules_org", "organization_id"),
        Index("idx_data_scope_metadata_rules_label", "label_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    label_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("data_scope_labels.id", ondelete="CASCADE"),
        nullable=False,
    )
    field_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("metadata_fields.id", ondelete="CASCADE"),
        nullable=False,
    )
    match_value: Mapped[str] = mapped_column(String(255), nullable=False)
