"""Recurring evaluation runs of a dataset (1.8.0, R18-11)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class EvaluationSchedule(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A cron schedule that starts runs as its owner."""

    __tablename__ = "evaluation_schedules"
    __table_args__ = (
        Index("idx_evaluation_schedules_due", "enabled", "next_run_at"),
        Index("idx_evaluation_schedules_org", "organization_id", "id"),
        Index("idx_evaluation_schedules_set", "evaluation_set_id"),
        Index("idx_evaluation_schedules_owner", "owner_id"),
        Index("idx_evaluation_schedules_notify", "notify_run_id"),
        Index("idx_evaluation_schedules_last_run", "last_run_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    evaluation_set_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("evaluation_sets.id", ondelete="CASCADE"), nullable=False
    )
    owner_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    cron: Mapped[str] = mapped_column(String(100), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    disabled_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # UTC. Null while disabled.
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("evaluation_runs.id", ondelete="SET NULL"), nullable=True
    )
    # Why the last tick started nothing; a code, never free text.
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # A started run whose result was not yet checked for a regression.
    notify_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("evaluation_runs.id", ondelete="SET NULL"), nullable=True
    )
