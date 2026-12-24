"""Requests and responses of the scope label API (R19-01)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCOPE_TYPE_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
MAX_SOURCES_PER_LABEL = 200
MAX_RULES_PER_LABEL = 50


def _clean(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    return cleaned


class MetadataRule(BaseModel):
    """Documents whose metadata field ``field_id`` has ``match_value`` carry the label."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    field_id: UUID
    match_value: str = Field(min_length=1, max_length=255)

    _strip = field_validator("match_value")(_clean)


class DataScopeCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_type: str = Field(pattern=SCOPE_TYPE_PATTERN)
    scope_value: str = Field(min_length=1, max_length=255)
    display_name: str = Field(min_length=1, max_length=255)
    external_source_ids: list[UUID] = Field(default_factory=list, max_length=MAX_SOURCES_PER_LABEL)
    metadata_rules: list[MetadataRule] = Field(default_factory=list, max_length=MAX_RULES_PER_LABEL)

    _strip = field_validator("scope_value", "display_name")(_clean)


class DataScopeUpdateRequest(BaseModel):
    """``scope_type`` and ``scope_value`` identify the label and never change. A list left out
    keeps the stored one; an empty list clears it."""

    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=255)
    is_active: bool = True
    external_source_ids: list[UUID] | None = Field(default=None, max_length=MAX_SOURCES_PER_LABEL)
    metadata_rules: list[MetadataRule] | None = Field(default=None, max_length=MAX_RULES_PER_LABEL)

    _strip = field_validator("display_name")(_clean)


class DataScopeResponse(BaseModel):
    id: UUID
    scope_type: str
    scope_value: str
    display_name: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DataScopeDetailResponse(DataScopeResponse):
    collection_count: int
    external_source_ids: list[UUID]
    metadata_rules: list[MetadataRule]


class DataScopeListResponse(BaseModel):
    items: list[DataScopeResponse]
    next_cursor: str | None = None


class CollectionScopeLabelsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label_ids: list[UUID] = Field(max_length=100)


class CollectionScopeLabelsResponse(BaseModel):
    collection_id: UUID
    labels: list[DataScopeResponse]
