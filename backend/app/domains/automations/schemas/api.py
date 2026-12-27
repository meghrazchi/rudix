"""Requests and answers of the automation pages (design T7). Texts for people are codes; the
pages have the sentences in six languages."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from app.domains.automations.schemas.choices import Schedule, ScheduleKind
from app.domains.chat.schemas.chat import AnswerLanguageMode
from app.models.automation_result import AutomationRating

SwitchState = Literal["on", "disabled_by_admin", "paused_by_operator", "feature_disabled"]
Cost = Literal["none", "low"]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AutomationOptions(_Request):
    """The part under "Advanced"."""

    email: bool = False
    notify_when_empty: bool = False
    answer_language: AnswerLanguageMode = "auto"
    ends_at: AwareDatetime | None = None
    max_cost_usd: float | None = Field(default=None, gt=0, le=100)


class PreviewRequest(_Request):
    recipe_key: str = Field(max_length=40)
    settings: dict[str, Any] = Field(default_factory=dict)
    answer_language: AnswerLanguageMode = "auto"


class CreateAutomationRequest(_Request):
    recipe_key: str = Field(max_length=40)
    name: str = Field(min_length=1, max_length=120)
    settings: dict[str, Any] = Field(default_factory=dict)
    schedule: Schedule
    options: AutomationOptions = Field(default_factory=AutomationOptions)
    # The preview the person saw; it becomes the first result when it fits the settings.
    preview_run_id: UUID | None = None

    @field_validator("name")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        text = " ".join(value.split())
        if not text:
            raise ValueError("write a name")
        return text


class UpdateAutomationRequest(_Request):
    revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    settings: dict[str, Any] | None = None
    schedule: Schedule | None = None
    options: AutomationOptions | None = None

    @field_validator("name")
    @classmethod
    def _not_blank(cls, value: str | None) -> str | None:
        return None if value is None else CreateAutomationRequest._not_blank(value)


class AutomationLimits(BaseModel):
    active: int
    maximum: int


class AutomationResponse(BaseModel):
    id: str
    name: str
    recipe_key: str
    settings: dict[str, Any]
    schedule: Schedule
    options: AutomationOptions
    status: str
    # Why it is paused: a code of docs/roadmap/AGENT_AUTOMATIONS_TECHNICAL_DESIGN.md, T10.
    pause_reason: str | None = None
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    last_news_at: datetime | None = None
    last_outcome: str | None = None
    revision: int
    created_at: datetime
    # True when none of the last eight results with news was opened: "Is this still useful?"
    unused: bool = False


class SavedAutomationResponse(AutomationResponse):
    limits: AutomationLimits


class AutomationListResponse(BaseModel):
    items: list[AutomationResponse]
    limits: AutomationLimits
    # Not ``on``: nothing runs; settings and results are kept.
    switch: SwitchState


class RunResponse(BaseModel):
    id: str
    automation_id: str
    kind: str
    status: str
    outcome: str | None = None
    # When a queued run is tried again.
    retry_at: datetime | None = None
    result_id: str | None = None


class GalleryItem(BaseModel):
    recipe_key: str
    schedules: list[ScheduleKind]
    default_schedule: Schedule
    default_settings: dict[str, Any]
    # Settings the person must fill in, such as ``question``.
    required: list[str]
    cost: Cost


class GalleryResponse(BaseModel):
    items: list[GalleryItem]
    switch: SwitchState


class DraftRequest(_Request):
    text: str = Field(min_length=1, max_length=2000)
    timezone: str = Field(default="UTC", max_length=64)
    # "Repeat this" below an answer: ``text`` is the question, no model is asked.
    repeat_question: bool = False

    @field_validator("timezone")
    @classmethod
    def _known_zone(cls, value: str) -> str:
        return Schedule(kind="manual", timezone=value).timezone


class Draft(BaseModel):
    recipe_key: str
    name: str
    settings: dict[str, Any]
    schedule: Schedule


class DraftResponse(BaseModel):
    # False: treat the text as a normal question.
    matched: bool
    draft: Draft | None = None
    # Codes of what was not understood, such as ``place_not_found``.
    notes: list[str] = Field(default_factory=list)


class AutomationRef(BaseModel):
    id: str
    name: str
    recipe_key: str


class ResultSummary(BaseModel):
    id: str
    automation: AutomationRef
    kind: str
    created_at: datetime
    late: bool
    counts: dict[str, int]
    read: bool


class ResultListResponse(BaseModel):
    items: list[ResultSummary]
    next_cursor: str | None = None
    unread: int


class ResultPart(BaseModel):
    """``type`` ``hidden`` has no content: "Part of this result is hidden ..."."""

    type: Literal["text", "list", "table", "pairs", "figures", "hidden"]
    content: dict[str, Any] = Field(default_factory=dict)


class ResultActions(BaseModel):
    rate: bool
    follow_up: bool
    edit: bool


class ResultResponse(ResultSummary):
    parts: list[ResultPart]
    rating: str | None = None
    can: ResultActions


class RatingRequest(_Request):
    rating: AutomationRating


class FollowUpResponse(BaseModel):
    chat_session_id: str
    # The place of the automation, for the source picker of the new chat.
    scope: dict[str, Any]


class AdminAutomation(BaseModel):
    """Name, type, and cost. Never settings or results: they are private."""

    id: str
    name: str
    recipe_key: str
    owner_id: str | None
    owner_name: str | None
    status: str
    pause_reason: str | None
    last_run_at: datetime | None
    last_outcome: str | None
    runs_this_month: int
    cost_this_month_usd: float


class AdminAutomationListResponse(BaseModel):
    items: list[AdminAutomation]
    next_cursor: str | None = None


class AdminAutomationSettings(BaseModel):
    enabled: bool
    email_allowed: bool
    monthly_budget_usd: float
    # True while the amount is the default of this installation.
    budget_is_default: bool
    used_this_month_usd: float
    results_this_month: int
    switch: SwitchState


class UpdateAdminAutomationSettings(_Request):
    enabled: bool | None = None
    email_allowed: bool | None = None
    monthly_budget_usd: float | None = Field(default=None, ge=0, le=1_000_000)
    use_default_budget: bool = False
