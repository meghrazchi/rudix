from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    ConnectorSyncJobStatus,
    ConnectorSyncRunStatus,
    SyncConflictStatus,
    SyncConflictType,
)


class ConnectorSyncJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "connector_sync_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'paused', 'disabled')",
            name="connector_sync_jobs_status_allowed",
        ),
        Index("idx_connector_sync_jobs_org_status", "organization_id", "status"),
        Index("idx_connector_sync_jobs_connection_id", "connection_id"),
        Index("idx_connector_sync_jobs_source_id", "external_source_id"),
        # Built concurrently by migration 20261128_0003 (R06-11 due-job scan); mirrored here.
        Index("idx_connector_sync_jobs_due", "status", "next_run_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("connector_connections.id", ondelete="CASCADE"),
        nullable=False,
    )
    external_source_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("external_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    collection_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("collections.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=ConnectorSyncJobStatus.active.value,
    )
    schedule_json: Mapped[dict] = mapped_column("schedule", JSON, nullable=False, default=dict)
    cursor_json: Mapped[dict] = mapped_column("cursor", JSON, nullable=False, default=dict)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 0.6.0 (migration 20261128_0002): when the job is next due; chain D maintains it.
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # When a full pass last completed; the schedule repeats one every
    # ``CONNECTOR_SYNC_FULL_PASS_DAYS`` (migration 20261227_0003).
    last_full_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # The full pass that found too many items missing and removed nothing; only a second one
    # may remove them (migration 20261228_0006). Not a foreign key: the run may be deleted.
    deletions_held_run_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)

    organization = relationship("Organization")
    connection = relationship("ConnectorConnection", back_populates="sync_jobs")
    external_source = relationship("ExternalSource", back_populates="sync_jobs")
    collection = relationship("Collection")
    sync_runs = relationship(
        "ConnectorSyncRun",
        back_populates="sync_job",
        cascade="all, delete-orphan",
    )


class ConnectorSyncRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "connector_sync_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'cancelled')",
            name="connector_sync_runs_status_allowed",
        ),
        CheckConstraint("items_seen >= 0", name="connector_sync_runs_items_seen_non_negative"),
        CheckConstraint("items_upserted >= 0", name="connector_sync_runs_upserted_non_negative"),
        CheckConstraint("items_deleted >= 0", name="connector_sync_runs_deleted_non_negative"),
        Index("idx_connector_sync_runs_org_status", "organization_id", "status"),
        Index("idx_connector_sync_runs_job_created", "sync_job_id", "created_at"),
        # Created by migration 20260605_0010; mirrored here (R04-02).
        Index("idx_connector_sync_runs_connection_status", "connection_id", "status"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    sync_job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("connector_sync_jobs.id", ondelete="CASCADE"),
        nullable=False,
    )
    connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("connector_connections.id", ondelete="CASCADE"),
        nullable=False,
    )
    external_source_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("external_sources.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=ConnectorSyncRunStatus.queued.value,
    )
    sync_version: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    items_seen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_upserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    items_deleted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cursor_before_json: Mapped[dict] = mapped_column(
        "cursor_before", JSON, nullable=False, default=dict
    )
    cursor_after_json: Mapped[dict] = mapped_column(
        "cursor_after", JSON, nullable=False, default=dict
    )
    trigger_type: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduled")
    celery_task_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_details_json: Mapped[dict] = mapped_column(
        "error_details", JSON, nullable=False, default=dict
    )
    # 0.6.0 (migration 20261128_0002): page checkpoints and the run lease (chain D).
    checkpoint_cursor: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    checkpoint_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pages_committed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Migration 20261228_0006. ``heartbeat_at`` says a worker is alive, ``last_progress_at``
    # that something was committed. The three counts go back to 0 with every progress.
    last_progress_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    deferral_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    resume_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # Why nobody works on the run now (rate_limit, error, cap, confirm), and until when.
    waiting_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resume_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Hashes of the last cursors and the number of pages without a new item.
    paging_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    items_skipped: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    deletions_held: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    organization = relationship("Organization")
    sync_job = relationship("ConnectorSyncJob", back_populates="sync_runs")
    connection = relationship("ConnectorConnection")
    external_source = relationship("ExternalSource")
    source_documents = relationship("SourceDocument", back_populates="sync_run")
    tombstones = relationship("ExternalItemTombstone", back_populates="sync_run")
    conflicts = relationship("SyncConflict", back_populates="sync_run")


class SyncConflict(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "connector_sync_conflicts"
    __table_args__ = (
        CheckConstraint(
            "conflict_type IN ('acl_changed', 'renamed', 'moved', 'permission_revoked')",
            name="connector_sync_conflicts_type_allowed",
        ),
        CheckConstraint(
            "status IN ('open', 'resolved', 'dismissed')",
            name="connector_sync_conflicts_status_allowed",
        ),
        Index(
            "idx_connector_sync_conflicts_org_conn_status",
            "organization_id",
            "connection_id",
            "status",
        ),
        Index("idx_connector_sync_conflicts_external_item", "external_item_id"),
        Index("idx_connector_sync_conflicts_created", "organization_id", "created_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    connection_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("connector_connections.id", ondelete="CASCADE"),
        nullable=False,
    )
    external_item_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("external_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    sync_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("connector_sync_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider_item_id: Mapped[str] = mapped_column(String(1024), nullable=False)
    conflict_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=SyncConflictType.acl_changed.value,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=SyncConflictStatus.open.value,
    )
    conflict_detail_json: Mapped[dict] = mapped_column(
        "conflict_detail", JSON, nullable=False, default=dict
    )
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_strategy: Mapped[str | None] = mapped_column(String(64), nullable=True)

    organization = relationship("Organization")
    connection = relationship("ConnectorConnection")
    external_item = relationship("ExternalItem")
    sync_run = relationship("ConnectorSyncRun", back_populates="conflicts")
    resolved_by = relationship("User", foreign_keys=[resolved_by_user_id])
