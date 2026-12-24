"""Per-organization retention of AI Protect records (D29)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class AiSecuritySettingsRequest(BaseModel):
    """``null`` goes back to the installation default."""

    model_config = ConfigDict(extra="forbid")

    event_retention_days: int | None = Field(default=None, ge=7, le=730)
    issue_retention_days: int | None = Field(default=None, ge=30, le=3650)


class AiSecuritySettingsResponse(BaseModel):
    monitoring_enabled: bool
    event_retention_days: int
    issue_retention_days: int
    event_retention_is_default: bool
    issue_retention_is_default: bool
