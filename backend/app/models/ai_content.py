"""Content detectors, data scan policies, findings, and rescans (1.9.0, R19-05 and R19-06).

A finding keeps which detector matched, how often, how sure, and where (page and chunk
index). The matched value is never stored (D31).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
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
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class ContentDetectorKind(StrEnum):
    builtin_pii = "builtin_pii"
    regex = "regex"
    keywords = "keywords"
    topic = "topic"


class ConfidenceBand(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"


class ScanScope(StrEnum):
    all = "all"
    collections = "collections"
    connector_sources = "connector_sources"


class ScanAction(StrEnum):
    allow = "allow"
    warn = "warn"
    restrict_from_ai = "restrict_from_ai"
    quarantine = "quarantine"
    reject = "reject"


class FindingStatus(StrEnum):
    open = "open"
    accepted = "accepted"
    remediated = "remediated"


class RescanStatus(StrEnum):
    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"


class RescanTrigger(StrEnum):
    manual = "manual"
    policy_changed = "policy_changed"
    detector_changed = "detector_changed"


ACTIVE_RESCAN_SQL = "status IN ('queued', 'running')"


def _in(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(item.value) for item in values)})"


def _organization() -> Mapped[UUID]:
    return mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )


def _user() -> Mapped[UUID | None]:
    return mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ContentDetector(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "content_detectors"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_content_detectors_name"),
        CheckConstraint(_in("kind", ContentDetectorKind), name="kind_allowed"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("NOT blocks_answers OR kind = 'topic'", name="blocks_answers_is_topic"),
        # One built-in detector per organization; makes the seeding idempotent.
        Index(
            "uq_content_detectors_builtin",
            "organization_id",
            unique=True,
            postgresql_where=text("kind = 'builtin_pii'"),
            sqlite_where=text("kind = 'builtin_pii'"),
        ),
        Index("idx_content_detectors_created_by", "created_by_id"),
        Index("idx_content_detectors_updated_by", "updated_by_id"),
    )

    organization_id: Mapped[UUID] = _organization()
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Validated per kind (``app/domains/ai_security/content/configs.py``).
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Topics only: the AI response policy refuses a question, context, or answer about it.
    blocks_answers: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_by_id: Mapped[UUID | None] = _user()
    updated_by_id: Mapped[UUID | None] = _user()


class DataScanPolicy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "data_scan_policies"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_data_scan_policies_name"),
        CheckConstraint(_in("scope", ScanScope), name="scope_allowed"),
        CheckConstraint(_in("action", ScanAction), name="action_allowed"),
        CheckConstraint("min_confidence IN ('medium', 'high')", name="min_confidence_allowed"),
        CheckConstraint("min_findings >= 1", name="min_findings_positive"),
        CheckConstraint("version >= 1", name="version_positive"),
        Index("idx_data_scan_policies_created_by", "created_by_id"),
        Index("idx_data_scan_policies_updated_by", "updated_by_id"),
    )

    organization_id: Mapped[UUID] = _organization()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    detector_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    scope: Mapped[str] = mapped_column(String(24), nullable=False, default="all")
    collection_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    source_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    min_findings: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    min_confidence: Mapped[str] = mapped_column(String(8), nullable=False, default="medium")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_id: Mapped[UUID | None] = _user()
    updated_by_id: Mapped[UUID | None] = _user()


class ContentFinding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "content_findings"
    __table_args__ = (
        UniqueConstraint("document_id", "detector_id", name="uq_content_findings_document"),
        CheckConstraint(_in("confidence", ConfidenceBand), name="confidence_allowed"),
        CheckConstraint(_in("status", FindingStatus), name="status_allowed"),
        CheckConstraint("match_count >= 0", name="match_count_not_negative"),
        # The list (newest first), the filter by detector, and retention.
        Index("idx_content_findings_org_seen", "organization_id", "last_seen_at", "id"),
        Index("idx_content_findings_detector", "detector_id"),
        Index("idx_content_findings_version", "document_version_id"),
        Index("idx_content_findings_reviewer", "reviewed_by_id"),
    )

    organization_id: Mapped[UUID] = _organization()
    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    document_version_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("document_versions.id", ondelete="SET NULL"), nullable=True
    )
    detector_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("content_detectors.id", ondelete="CASCADE"), nullable=False
    )
    detector_version: Mapped[int] = mapped_column(Integer, nullable=False)
    match_count: Mapped[int] = mapped_column(Integer, nullable=False)
    confidence: Mapped[str] = mapped_column(String(8), nullable=False)
    # Bounded: ``[{"page": int | null, "chunk_index": int | null, "count": int}]``.
    locations: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    # More people than one team can reach the document (R19-06); recomputed on access changes.
    over_shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reviewed_by_id: Mapped[UUID | None] = _user()
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DataScanRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One rescan of an organization's documents. ``cursor_document_id`` is the last document
    that is done, so a killed worker resumes behind it."""

    __tablename__ = "data_scan_runs"
    __table_args__ = (
        CheckConstraint(_in("status", RescanStatus), name="status_allowed"),
        CheckConstraint(_in("trigger", RescanTrigger), name="trigger_allowed"),
        UniqueConstraint("organization_id", "idempotency_key", name="uq_data_scan_runs_key"),
        # At most one unfinished rescan per organization.
        Index(
            "uq_data_scan_runs_active",
            "organization_id",
            unique=True,
            postgresql_where=text(ACTIVE_RESCAN_SQL),
            sqlite_where=text(ACTIVE_RESCAN_SQL),
        ),
        Index("idx_data_scan_runs_requested_by", "requested_by_id"),
    )

    organization_id: Mapped[UUID] = _organization()
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    trigger: Mapped[str] = mapped_column(String(24), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    cursor_document_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # A policy or detector changed while the run was active: start again when it ends.
    restart_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    documents_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    documents_scanned: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    documents_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # The document being scanned and how often it was tried: one that kills its worker is
    # passed over after a few tries.
    attempt_document_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # The next batch may start at this time; also the lease of a running one.
    next_batch_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requested_by_id: Mapped[UUID | None] = _user()
