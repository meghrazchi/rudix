"""Detection policies and the issues they open (1.9.0, R19-03 and R19-04).

An issue holds identifiers, counts, and fixed words. It never holds a prompt, an answer, a
matched value, or model output (D26, D31); its title is a template. ``correlation_key`` names
what the issue is about (one agent run, one chat session, or one actor): a partial unique
index allows one unresolved issue per policy and key, so a repeat updates it.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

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
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.common import TimestampMixin, UUIDPrimaryKeyMixin


class DetectorKey(StrEnum):
    cross_scope_exposure = "cross_scope_exposure"
    mass_destructive_writes = "mass_destructive_writes"
    data_harvesting = "data_harvesting"
    broad_sharing = "broad_sharing"
    restricted_topic = "restricted_topic"
    sensitive_output = "sensitive_output"


class ThreatType(StrEnum):
    sensitive_data_exfiltration = "sensitive_data_exfiltration"
    mass_destructive_writes = "mass_destructive_writes"
    data_harvesting = "data_harvesting"
    broad_sharing = "broad_sharing"
    restricted_topic = "restricted_topic"
    sensitive_data_in_output = "sensitive_data_in_output"


class IssueSeverity(StrEnum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class PolicyAction(StrEnum):
    record = "record"
    alert = "alert"
    require_approval = "require_approval"
    block = "block"


class PolicyTarget(StrEnum):
    all = "all"
    agents = "agents"
    assistant = "assistant"
    listed = "listed"


class IssueSource(StrEnum):
    """Who acted when the issue was opened; there is no agent entity yet."""

    assistant = "assistant"  # a chat answer, a share, a bot reply
    agent = "agent"  # an agent run and its tools
    mcp = "mcp"  # a client that calls tools over MCP


class IssueStatus(StrEnum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"
    false_positive = "false_positive"


UNRESOLVED_STATUSES = (IssueStatus.open, IssueStatus.acknowledged)
UNRESOLVED_SQL = "status IN ('open', 'acknowledged')"


def _in(column: str, values: type[StrEnum]) -> str:
    return f"{column} IN ({', '.join(repr(item.value) for item in values)})"


class AiSecurityPolicy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "ai_security_policies"
    __table_args__ = (
        UniqueConstraint("organization_id", "name", name="uq_ai_security_policies_name"),
        CheckConstraint(_in("detector", DetectorKey), name="detector_allowed"),
        CheckConstraint(_in("severity", IssueSeverity), name="severity_allowed"),
        CheckConstraint(_in("action", PolicyAction), name="action_allowed"),
        CheckConstraint(_in("applies_to", PolicyTarget), name="applies_to_allowed"),
        CheckConstraint("version >= 1", name="version_positive"),
        # One built-in policy per detector; makes the seeding idempotent.
        Index(
            "uq_ai_security_policies_builtin",
            "organization_id",
            "detector",
            unique=True,
            postgresql_where=text("is_builtin"),
            sqlite_where=text("is_builtin"),
        ),
        Index("idx_ai_security_policies_created_by", "created_by_id"),
        Index("idx_ai_security_policies_updated_by", "updated_by_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    detector: Mapped[str] = mapped_column(String(32), nullable=False)
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    # Validated by the detector's threshold model; missing keys mean its defaults.
    thresholds: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    applies_to: Mapped[str] = mapped_column(String(16), nullable=False, default="all")
    # For ``listed``; empty while no agent entity exists.
    agent_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    action: Mapped[str] = mapped_column(String(20), nullable=False, default="record")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class AiSecurityIssue(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "ai_security_issues"
    __table_args__ = (
        CheckConstraint(_in("detector", DetectorKey), name="detector_allowed"),
        CheckConstraint(_in("threat_type", ThreatType), name="threat_type_allowed"),
        CheckConstraint(_in("severity", IssueSeverity), name="severity_allowed"),
        CheckConstraint(_in("status", IssueStatus), name="status_allowed"),
        CheckConstraint(_in("source", IssueSource), name="source_allowed"),
        Index(
            "uq_ai_security_issues_unresolved",
            "organization_id",
            "policy_id",
            "correlation_key",
            unique=True,
            postgresql_where=text(UNRESOLVED_SQL),
            sqlite_where=text(UNRESOLVED_SQL),
        ),
        # The list (newest first), the closed-issue lookup of the engine, and retention.
        Index("idx_ai_security_issues_org_seen", "organization_id", "last_seen_at", "id"),
        # The daily counts, by the day an issue was opened.
        Index("idx_ai_security_issues_org_created", "organization_id", "created_at"),
        Index("idx_ai_security_issues_key", "organization_id", "policy_id", "correlation_key"),
        Index("idx_ai_security_issues_policy", "policy_id"),
        Index("idx_ai_security_issues_actor", "actor_user_id"),
        Index("idx_ai_security_issues_assignee", "assignee_user_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    policy_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ai_security_policies.id", ondelete="SET NULL"),
        nullable=True,
    )
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    detector: Mapped[str] = mapped_column(String(32), nullable=False)
    threat_type: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    # Set when a person chose the severity; the engine then no longer raises it.
    severity_is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="open")
    correlation_key: Mapped[str] = mapped_column(String(80), nullable=False)
    # Fixed when the issue is opened, unlike the run and session, which follow the last event.
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="assistant", server_default="assistant"
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    assignee_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # No agent entity exists yet: always NULL.
    agent_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # No foreign keys: an issue outlives the run or session it names.
    agent_run_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    chat_session_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Events up to this sequence belong to this issue; after it is closed, only later events
    # can open a new one for the same key.
    last_event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    resource_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    out_of_scope_resource_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Bounded lists of document ids; the two counts are the real numbers.
    resource_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    out_of_scope_resource_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    resolution_note: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AiSecurityIssueEvent(UUIDPrimaryKeyMixin, Base):
    """An activity event that is evidence for an issue.

    ``event_id`` has no foreign key: events are kept for a shorter time than issues, and
    their monthly partitions are dropped whole.
    """

    __tablename__ = "ai_security_issue_events"
    __table_args__ = (
        UniqueConstraint("issue_id", "event_id", name="uq_ai_security_issue_events"),
        Index("idx_ai_security_issue_events_order", "issue_id", "event_sequence"),
        Index("idx_ai_security_issue_events_org", "organization_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    issue_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ai_security_issues.id", ondelete="CASCADE"),
        nullable=False,
    )
    event_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    event_sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AiSecurityIssueNote(UUIDPrimaryKeyMixin, Base):
    """A triage comment written by a person; never written by the engine."""

    __tablename__ = "ai_security_issue_notes"
    __table_args__ = (
        Index("idx_ai_security_issue_notes_issue", "issue_id", "created_at"),
        Index("idx_ai_security_issue_notes_org", "organization_id"),
        Index("idx_ai_security_issue_notes_author", "author_user_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    issue_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("ai_security_issues.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_user_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    body: Mapped[str] = mapped_column(String(4000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
