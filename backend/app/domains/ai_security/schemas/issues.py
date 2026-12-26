"""Requests and responses of the issue API (R19-04, D26, D27).

A list never names the actor: it carries a pseudonym that is stable inside the organization.
The name appears in the detail response, whose view is audited.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.ai_activity import (
    ActivityKind,
    ActivityOutcome,
    ActivitySurface,
    AudienceKind,
    DestinationType,
)
from app.models.ai_security import (
    DetectorKey,
    IssueSeverity,
    IssueSource,
    IssueStatus,
    ThreatType,
)


class PersonRef(BaseModel):
    user_id: UUID
    display_name: str | None


class IssueSummary(BaseModel):
    id: UUID
    title: str
    detector: DetectorKey
    threat_type: ThreatType
    severity: IssueSeverity
    status: IssueStatus
    source: IssueSource
    policy_id: UUID | None
    policy_version: int
    # Pseudonym of the actor, or null when the activity had none.
    actor_label: str | None
    assignee: PersonRef | None
    first_seen_at: datetime
    last_seen_at: datetime
    event_count: int
    resource_count: int
    out_of_scope_resource_count: int


class IssueListResponse(BaseModel):
    items: list[IssueSummary]
    next_cursor: str | None = None


class IssueResource(BaseModel):
    document_id: UUID
    title: str
    out_of_scope: bool


class IssueNote(BaseModel):
    id: UUID
    author: PersonRef | None
    body: str
    created_at: datetime


class IssueDetail(IssueSummary):
    actor: PersonRef | None
    # A run names its user to anyone who may open agent runs, so it is not in the list.
    agent_run_id: UUID | None
    chat_session_id: UUID | None
    resolution_note: str | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime
    # Documents the viewer may open; the others are only counted.
    resources: list[IssueResource]
    hidden_resource_count: int
    notes: list[IssueNote]


class IssueUpdateRequest(BaseModel):
    """Only the fields that are sent change; ``assignee_user_id: null`` removes the assignee."""

    model_config = ConfigDict(extra="forbid")

    status: IssueStatus | None = None
    severity: IssueSeverity | None = None
    assignee_user_id: UUID | None = None
    resolution_note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def _changes_something(self) -> IssueUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("at least one field is required")
        return self


class IssueNoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)

    @field_validator("body")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class TimelineDocument(BaseModel):
    document_id: UUID
    title: str


class TimelineContent(BaseModel):
    """Text read from the source record for this request; never stored with the issue."""

    prompt: str | None = None
    answer: str | None = None
    tool_arguments: str | None = None
    tool_output: str | None = None
    truncated: bool = False


class TimelineStep(BaseModel):
    event_id: UUID
    sequence: int
    occurred_at: datetime
    # The step is evidence: ``sensitive_data_access``, ``broad_sharing``, ``destructive_write``.
    tag: str | None
    # False: the event is older than the retention window; only its time is left.
    available: bool = True
    kind: ActivityKind | None = None
    surface: ActivitySurface | None = None
    outcome: ActivityOutcome | None = None
    tool_name: str | None = None
    destination_type: DestinationType | None = None
    audience_kind: AudienceKind | None = None
    audience_size: int | None = None
    document_count: int = 0
    sensitive_finding_count: int = 0
    # Documents the viewer may open (bounded); ``document_count`` is the real number.
    documents: list[TimelineDocument] = Field(default_factory=list)
    content: TimelineContent | None = None


class TimelineRun(BaseModel):
    """The agent run behind the issue, from its trace; no objective and no text."""

    id: UUID
    status: str
    surface: str
    started_at: datetime | None
    completed_at: datetime | None
    tool_call_count: int


class TimelineResponse(BaseModel):
    steps: list[TimelineStep]
    next_cursor: str | None = None
    agent_run: TimelineRun | None = None
    content_included: bool = False
