"""Results of automations: parts, the documents behind each part, and who opened it (AU-02).

A part keeps every document it was made from, not only the cited ones: a reader sees it only
while they may read all of them (docs/roadmap/AGENT_AUTOMATIONS_PLAN.md, 7.3).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.automation import allowed
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class AutomationResultKind(StrEnum):
    news = "news"
    nothing_new = "nothing_new"
    preview = "preview"


class AutomationPartType(StrEnum):
    text = "text"
    list = "list"
    table = "table"
    pairs = "pairs"
    figures = "figures"


class AutomationRating(StrEnum):
    useful = "useful"
    not_useful = "not_useful"


class AutomationResult(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "automation_results"
    __table_args__ = (
        CheckConstraint(allowed("kind", AutomationResultKind), name="kind_allowed"),
        UniqueConstraint("run_id", name="uq_automation_results_run"),
        Index("idx_automation_results_inbox", "organization_id", "owner_id", "created_at"),
        Index("idx_automation_results_automation", "automation_id", "created_at"),
        Index("idx_automation_results_owner", "owner_id"),
        Index("idx_automation_results_expires", "expires_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    automation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("automations.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("automation_runs.id", ondelete="CASCADE"), nullable=False
    )
    # The person it was made for. An admin who takes the automation over does not get it.
    owner_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    summary_counts: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    late: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Set once by the delivery task, so a repeated message sends nothing.
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AutomationResultPart(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "automation_result_parts"
    __table_args__ = (
        CheckConstraint(allowed("type", AutomationPartType), name="type_allowed"),
        UniqueConstraint("result_id", "position", name="uq_automation_result_parts_position"),
        Index("idx_automation_result_parts_org", "organization_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    result_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("automation_results.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    # How many source rows were saved. Fewer rows later means a document is gone: the part
    # is not shown.
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AutomationResultSource(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "automation_result_sources"
    __table_args__ = (
        UniqueConstraint("part_id", "document_id", name="uq_automation_result_sources_document"),
        Index("idx_automation_result_sources_document", "document_id"),
        Index("idx_automation_result_sources_org", "organization_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    part_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("automation_result_parts.id", ondelete="CASCADE"),
        nullable=False,
    )
    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    cited: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class AutomationResultRead(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "automation_result_reads"
    __table_args__ = (
        CheckConstraint(
            f"rating IS NULL OR {allowed('rating', AutomationRating)}", name="rating_allowed"
        ),
        UniqueConstraint("result_id", "user_id", name="uq_automation_result_reads_user"),
        Index("idx_automation_result_reads_user", "user_id"),
        Index("idx_automation_result_reads_org", "organization_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    result_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("automation_results.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rating: Mapped[str | None] = mapped_column(String(16), nullable=True)
    rating_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
