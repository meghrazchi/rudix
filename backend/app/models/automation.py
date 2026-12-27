"""Automations: what a person turned on, and each time it ran (AU-02).

Results are in ``app.models.automation_result``.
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
    Float,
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


class AutomationStatus(StrEnum):
    # Made by a preview and not turned on yet; removed after a day.
    draft = "draft"
    active = "active"
    paused = "paused"


class AutomationTrigger(StrEnum):
    schedule = "schedule"
    event = "event"
    manual = "manual"


class AutomationRunKind(StrEnum):
    schedule = "schedule"
    event = "event"
    manual = "manual"
    preview = "preview"


class AutomationRunStatus(StrEnum):
    queued = "queued"
    running = "running"
    finished = "finished"
    skipped = "skipped"
    failed = "failed"
    cancelled = "cancelled"


LIVE_RUN_STATUSES = (AutomationRunStatus.queued.value, AutomationRunStatus.running.value)


def allowed(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(value.value) for value in values)})"


class Automation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One recipe with its settings and time, run with the permissions of its owner."""

    __tablename__ = "automations"
    __table_args__ = (
        CheckConstraint(allowed("status", AutomationStatus), name="status_allowed"),
        CheckConstraint(allowed("trigger_type", AutomationTrigger), name="trigger_allowed"),
        CheckConstraint(
            "(status = 'paused') = (pause_reason IS NOT NULL)", name="paused_has_reason"
        ),
        CheckConstraint("status = 'active' OR next_run_at IS NULL", name="only_active_is_due"),
        UniqueConstraint(
            "organization_id", "owner_id", "idempotency_key", name="uq_automations_idempotency"
        ),
        Index(
            "idx_automations_due",
            "next_run_at",
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
        Index("idx_automations_org_owner", "organization_id", "owner_id", "status"),
        Index("idx_automations_owner", "owner_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    # Null only after the account was deleted; such an automation is paused.
    owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    recipe_key: Mapped[str] = mapped_column(String(40), nullable=False)
    recipe_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # The choice as the person made it ("weekly, Monday, 08:00"); ``cron`` is made from it.
    schedule: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    cron: Mapped[str | None] = mapped_column(String(100), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AutomationStatus.active.value
    )
    pause_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The last successful run: what "since last time" means.
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_news_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_outcome_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # What a recipe remembers between runs: IDs, hashes, and codes, never document text.
    memory: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    email_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notify_when_empty: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    answer_language: Mapped[str] = mapped_column(String(24), nullable=False, default="auto")
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    max_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    request_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AutomationRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One execution; unique per planned time, so a tick never runs twice."""

    __tablename__ = "automation_runs"
    __table_args__ = (
        CheckConstraint(allowed("status", AutomationRunStatus), name="status_allowed"),
        CheckConstraint(allowed("kind", AutomationRunKind), name="kind_allowed"),
        UniqueConstraint("automation_id", "tick_key", name="uq_automation_runs_tick"),
        Index("idx_automation_runs_automation", "automation_id", "created_at"),
        Index("idx_automation_runs_org_status", "organization_id", "status"),
        Index("idx_automation_runs_org_created", "organization_id", "created_at"),
        Index(
            "idx_automation_runs_live",
            "status",
            "lease_expires_at",
            postgresql_where=text("status IN ('queued', 'running')"),
            sqlite_where=text("status IN ('queued', 'running')"),
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    automation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("automations.id", ondelete="CASCADE"), nullable=False
    )
    tick_key: Mapped[str] = mapped_column(String(120), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=AutomationRunStatus.queued.value
    )
    outcome_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    planned_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # A queued run is sent (again) by the poll once this time is reached.
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    settings_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    recipe_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    documents_checked: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    documents_changed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cost_reserved_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    # Step, duration, count, and code; no text.
    step_log: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)


class AutomationSeenDocument(Base):
    """What the last successful run of a change list saw: document and change marker."""

    __tablename__ = "automation_seen_documents"
    __table_args__ = (
        Index("idx_automation_seen_documents_document", "document_id"),
        Index("idx_automation_seen_documents_org", "organization_id"),
    )

    automation_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("automations.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    marker: Mapped[str] = mapped_column(String(80), nullable=False)


class AutomationOrgSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Switch and budget of one organization; the row lock that orders budget reservations."""

    __tablename__ = "automation_org_settings"
    __table_args__ = (
        UniqueConstraint("organization_id", name="uq_automation_org_settings_org"),
        CheckConstraint(
            "monthly_budget_usd IS NULL OR monthly_budget_usd >= 0", name="budget_not_negative"
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Null: AUTOMATION_ORG_MONTHLY_BUDGET_USD.
    monthly_budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    email_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Spent and reserved in ``budget_month`` ("2027-01", UTC). Kept here and not summed from
    # the runs: deleting an automation must not give its money back.
    budget_month: Mapped[str | None] = mapped_column(String(7), nullable=True)
    budget_used_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    # The month and step ("2027-01:80") for which admins were told.
    budget_warned: Mapped[str | None] = mapped_column(String(16), nullable=True)
