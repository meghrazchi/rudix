"""Daily counts of AI Protect (1.9.0, R19-08), derived from issues and activity events.

Rows hold counts and identifiers of policies and topics, never a person, a document, or text.
Two metrics are markers instead of counts: a day without them was not watched, so its missing
counts mean "no data" and not zero.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import UUIDPrimaryKeyMixin


class StatMetric(StrEnum):
    # Issues by the UTC day they were opened, source, and policy.
    issues_opened = "issues_opened"
    # Answers and outgoing content by the UTC day they happened, topic, and confidence.
    topic_detected = "topic_detected"
    # Markers: the engine, or the topic step, was working on this day.
    engine_active = "engine_active"
    topics_active = "topics_active"


COUNTED = (StatMetric.issues_opened, StatMetric.topic_detected)


class AiSecurityDailyStat(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "ai_security_daily_stats"
    __table_args__ = (
        # Serves the period queries too: they name the organization and a range of days.
        UniqueConstraint("organization_id", "day", "slot", name="uq_ai_security_daily_stats_slot"),
        CheckConstraint(
            f"metric IN ({', '.join(repr(item.value) for item in StatMetric)})",
            name="metric_allowed",
        ),
        CheckConstraint("count >= 0", name="count_not_negative"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    day: Mapped[date] = mapped_column(Date, nullable=False)
    metric: Mapped[str] = mapped_column(String(24), nullable=False)
    # Metric and dimensions as one value: several of them are NULL, which a unique constraint
    # would not compare.
    slot: Mapped[str] = mapped_column(String(160), nullable=False)
    source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # No agent entity exists yet: always NULL.
    agent_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # No foreign keys: a count outlives what it counted.
    policy_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    threat_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    topic_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    confidence: Mapped[str | None] = mapped_column(String(8), nullable=True)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
