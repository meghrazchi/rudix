"""Requests and responses of the detection policy API (R19-03)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.ai_security import (
    DetectorKey,
    IssueSeverity,
    PolicyAction,
    PolicyTarget,
    ThreatType,
)


class PolicyFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    enabled: bool = False
    severity: IssueSeverity
    # Validated against the detector's threshold model; a missing key means its default.
    thresholds: dict[str, Any] = Field(default_factory=dict, max_length=20)
    applies_to: PolicyTarget = PolicyTarget.all
    action: PolicyAction = PolicyAction.record

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class PolicyCreateRequest(PolicyFields):
    detector: DetectorKey


class PolicyUpdateRequest(PolicyFields):
    """The detector never changes. ``version`` is the version the change is based on."""

    version: int = Field(ge=1)


class PolicyResponse(BaseModel):
    id: UUID
    name: str
    detector: DetectorKey
    threat_type: ThreatType
    is_builtin: bool
    enabled: bool
    severity: IssueSeverity
    # The values in effect, defaults filled in.
    thresholds: dict[str, Any]
    applies_to: PolicyTarget
    action: PolicyAction
    version: int
    created_at: datetime
    updated_at: datetime


class DetectorResponse(BaseModel):
    key: DetectorKey
    # False: not part of this release yet, no policy can use it.
    available: bool
    threat_type: ThreatType | None = None
    default_severity: IssueSeverity | None = None
    default_thresholds: dict[str, Any] = Field(default_factory=dict)
    threshold_schema: dict[str, Any] = Field(default_factory=dict)
    actions: list[PolicyAction] = Field(default_factory=list)


class PolicyListResponse(BaseModel):
    items: list[PolicyResponse]
    detectors: list[DetectorResponse]
    # False: ``require_approval`` and ``block`` have no effect and cannot be chosen.
    inline_guard_enabled: bool = False
