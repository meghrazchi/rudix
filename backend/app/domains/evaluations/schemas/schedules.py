"""Request and response shapes of the evaluation schedules (R18-11)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.domains.evaluations.schemas.evaluations import EvaluationRunConfig


class ScheduleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evaluation_set_id: str = Field(max_length=64)
    name: str = Field(min_length=1, max_length=120)
    cron: str = Field(min_length=9, max_length=100)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    enabled: bool = True
    config: EvaluationRunConfig = Field(default_factory=EvaluationRunConfig)


class ScheduleUpdateRequest(BaseModel):
    """Any change makes the caller the owner: the runs use the owner's permissions."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    cron: str | None = Field(default=None, min_length=9, max_length=100)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    enabled: bool | None = None
    config: EvaluationRunConfig | None = None


class ScheduleResponse(BaseModel):
    schedule_id: str
    evaluation_set_id: str
    owner_id: str | None
    name: str
    cron: str
    timezone: str
    enabled: bool
    disabled_reason: str | None
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_run_id: str | None
    last_error_code: str | None
    config: EvaluationRunConfig
    created_at: datetime
    updated_at: datetime


class ScheduleListResponse(BaseModel):
    items: list[ScheduleResponse]
    next_after_id: str | None = None
