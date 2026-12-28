"""Content-free record of assistant and agent actions (1.9.0, R19-02, D29).

``ai_activity_events`` holds identifiers, counts, and fixed words only: no prompt, answer, or
document text, and no foreign keys (an event outlives the rows it names). On PostgreSQL the table is range-partitioned by ``occurred_at`` (one partition per
UTC month plus a default partition, see ``app/db/ai_activity_partitions.py``), so every
unique key carries ``occurred_at``. ``sequence`` is a per-organization order assigned under
the row lock of ``ai_security_engine_state``; the detection engine reads by it.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class ActivitySurface(StrEnum):
    web = "web"
    api = "api"
    bot = "bot"
    mcp = "mcp"
    automation = "automation"


class ActivityKind(StrEnum):
    prompt = "prompt"
    retrieve = "retrieve"
    generate = "generate"
    tool_read = "tool_read"
    tool_write = "tool_write"
    tool_delete = "tool_delete"
    send = "send"
    share = "share"


class ActivityOutcome(StrEnum):
    succeeded = "succeeded"
    failed = "failed"
    denied = "denied"


class DestinationType(StrEnum):
    bot_channel = "bot_channel"
    answer_share = "answer_share"
    chat_share = "chat_share"
    agent_trace_share = "agent_trace_share"
    webhook = "webhook"
    mcp_server = "mcp_server"


class AudienceKind(StrEnum):
    users = "users"  # a named list of members
    organization = "organization"  # every member
    channel = "channel"  # a bot channel; its size is unknown
    external = "external"  # a system outside Rudix
    public = "public"  # anyone with the link


def _in(column: str, values: type[StrEnum], *, nullable: bool = False) -> str:
    listed = ", ".join(f"'{item.value}'" for item in values)
    condition = f"{column} IN ({listed})"
    return f"{column} IS NULL OR {condition}" if nullable else condition


class AiActivityEvent(Base):
    __tablename__ = "ai_activity_events"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "idempotency_key",
            "occurred_at",
            name="uq_ai_activity_events_idempotency",
        ),
        UniqueConstraint(
            "organization_id", "sequence", "occurred_at", name="uq_ai_activity_events_sequence"
        ),
        CheckConstraint(_in("surface", ActivitySurface), name="surface_allowed"),
        CheckConstraint(_in("kind", ActivityKind), name="kind_allowed"),
        CheckConstraint(_in("outcome", ActivityOutcome), name="outcome_allowed"),
        CheckConstraint(
            _in("destination_type", DestinationType, nullable=True), name="destination_allowed"
        ),
        CheckConstraint(_in("audience_kind", AudienceKind, nullable=True), name="audience_allowed"),
        CheckConstraint("document_count >= 0", name="document_count_not_negative"),
        Index("idx_ai_activity_events_org_time", "organization_id", "occurred_at"),
        Index(
            "idx_ai_activity_events_session", "organization_id", "chat_session_id", "occurred_at"
        ),
        Index("idx_ai_activity_events_run", "organization_id", "agent_run_id", "occurred_at"),
        Index("idx_ai_activity_events_actor", "organization_id", "actor_user_id", "occurred_at"),
        {"postgresql_partition_by": "RANGE (occurred_at)"},
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    # No foreign key: partition upkeep would lock ``organizations`` through it. Retention
    # deletes the events of organizations that are gone.
    organization_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    surface: Mapped[str] = mapped_column(String(16), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False, default="succeeded")
    actor_user_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # No agent entity exists yet, so nothing fills ``agent_id``; runs are correlated by
    # ``agent_run_id``.
    agent_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    agent_run_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    chat_session_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    chat_message_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    destination_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    destination_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    destination_scope_label_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    audience_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    audience_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Bounded lists of UUID strings; ``document_count`` is the real number.
    document_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    document_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    collection_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    scope_label_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    sensitive_finding_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Topic detectors (R19-05) that match the question, its context, or the answer with at
    # least medium confidence, and those among them with high confidence.
    restricted_topic_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    high_confidence_topic_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # Findings in the outgoing text itself, counted by the outbound guard (R19-07); NULL when
    # the text was not checked.
    output_finding_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AiSecurityEngineState(Base):
    """One row per organization with activity: its order, its cursor, and its dispatch lease."""

    __tablename__ = "ai_security_engine_state"
    __table_args__ = (
        CheckConstraint("processed_sequence <= last_sequence", name="cursor_not_ahead"),
        CheckConstraint("topics_sequence <= processed_sequence", name="topics_not_ahead"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    last_sequence: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    processed_sequence: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Restricted topics are added by a step of its own, which calls models: the last event it
    # is done with, and its dispatch lease.
    topics_sequence: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    topics_dispatched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # When retention last worked on the organization; the longest ago goes first.
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class OrgAiSecuritySettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-organization retention (D29); NULL uses the installation default."""

    __tablename__ = "org_ai_security_settings"
    __table_args__ = (
        UniqueConstraint("organization_id", name="uq_org_ai_security_settings_org"),
        CheckConstraint(
            "event_retention_days IS NULL OR event_retention_days BETWEEN 7 AND 730",
            name="event_retention_range",
        ),
        CheckConstraint(
            "issue_retention_days IS NULL OR issue_retention_days BETWEEN 30 AND 3650",
            name="issue_retention_range",
        ),
        Index("idx_org_ai_security_settings_updated_by", "updated_by_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    event_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    issue_retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Tells members in the interface that AI activity is monitored for security.
    show_monitoring_notice: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    updated_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
