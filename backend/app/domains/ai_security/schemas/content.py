"""Requests and responses of the content detector API (R19-05)."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.ai_content import ConfidenceBand, ContentDetectorKind


class DetectorFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    # Validated per kind; see docs/07.
    config: dict[str, Any] = Field(default_factory=dict, max_length=10)
    enabled: bool = True
    # Topics only: the chat refuses a question, context, or answer about this topic.
    blocks_answers: bool = False

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned


class DetectorCreateRequest(DetectorFields):
    kind: ContentDetectorKind
    # Convert this entry of ``blocked_topics`` of the AI response policy into a topic
    # detector: ``blocks_answers`` is set. The entry itself keeps its substring behaviour.
    converted_from_blocked_topic: str | None = Field(default=None, min_length=1, max_length=500)


class DetectorUpdateRequest(DetectorFields):
    """The kind never changes. ``version`` is the version the change is based on."""

    version: int = Field(ge=1)


class ContentDetectorResponse(BaseModel):
    id: UUID
    kind: ContentDetectorKind
    name: str
    config: dict[str, Any]
    enabled: bool
    blocks_answers: bool
    version: int
    created_at: datetime
    updated_at: datetime


class ContentDetectorListResponse(BaseModel):
    items: list[ContentDetectorResponse]


class DetectorTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=20_000)


class DetectorTestResponse(BaseModel):
    """Counts only: the matched text and its position are not returned."""

    detector_id: UUID
    detector_version: int
    matched: bool
    count: int
    confidence: ConfidenceBand | None
    categories: dict[str, int]
    # ``timeout``, ``failed``: the check did not finish and says nothing about the text.
    error: str | None
