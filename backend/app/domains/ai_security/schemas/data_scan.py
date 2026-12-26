"""Contracts of data scan policies, findings, insights, and rescans (R19-06)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.ai_content import (
    ConfidenceBand,
    ContentDetectorKind,
    FindingStatus,
    RescanStatus,
    RescanTrigger,
    ScanAction,
    ScanScope,
)


class DataScanPolicyFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    enabled: bool = True
    detector_ids: list[UUID] = Field(min_length=1, max_length=100)
    scope: ScanScope = ScanScope.all
    # Required by, and only allowed with, the scope of the same name.
    collection_ids: list[UUID] = Field(default_factory=list, max_length=200)
    source_ids: list[UUID] = Field(default_factory=list, max_length=200)
    action: ScanAction
    min_findings: int = Field(default=1, ge=1, le=100_000)
    min_confidence: Literal[ConfidenceBand.medium, ConfidenceBand.high] = ConfidenceBand.medium

    @field_validator("name")
    @classmethod
    def _strip(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be blank")
        return cleaned

    @field_validator("detector_ids", "collection_ids", "source_ids")
    @classmethod
    def _unique(cls, value: list[UUID]) -> list[UUID]:
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _scope_has_its_ids(self) -> DataScanPolicyFields:
        for scope, ids, name in (
            (ScanScope.collections, self.collection_ids, "collection_ids"),
            (ScanScope.connector_sources, self.source_ids, "source_ids"),
        ):
            if (self.scope is scope) != bool(ids):
                raise ValueError(f"{name} goes with the scope {scope.value}")
        return self


class DataScanPolicyCreateRequest(DataScanPolicyFields):
    pass


class DataScanPolicyUpdateRequest(DataScanPolicyFields):
    """``version`` is the version the change is based on."""

    version: int = Field(ge=1)


class DataScanPolicyResponse(BaseModel):
    id: UUID
    name: str
    enabled: bool
    detector_ids: list[UUID]
    scope: ScanScope
    collection_ids: list[UUID]
    source_ids: list[UUID]
    action: ScanAction
    min_findings: int
    min_confidence: ConfidenceBand
    version: int
    created_at: datetime
    updated_at: datetime


class DataScanPolicyListResponse(BaseModel):
    # ``enforced`` is False while ``data_scan_policies_v2`` is off for the organization.
    enforced: bool
    items: list[DataScanPolicyResponse]


class FindingLocation(BaseModel):
    page: int | None
    chunk_index: int | None
    count: int


class FindingResponse(BaseModel):
    """Counts and places only: matched text is never stored. ``document_name`` is null when
    the caller may not open the document."""

    id: UUID
    document_id: UUID
    document_name: str | None
    document_version_id: UUID | None
    document_restricted_from_ai: bool
    detector_id: UUID
    detector_name: str
    detector_kind: ContentDetectorKind
    detector_version: int
    match_count: int
    confidence: ConfidenceBand
    locations: list[FindingLocation]
    status: FindingStatus
    over_shared: bool
    first_seen_at: datetime
    last_seen_at: datetime
    reviewed_by_id: UUID | None
    reviewed_at: datetime | None


class FindingListResponse(BaseModel):
    items: list[FindingResponse]
    next_cursor: str | None


class FindingUpdateRequest(BaseModel):
    """``accepted``: the finding is known and right; policies ignore it until it grows.
    ``remediated`` is set by a scan that no longer finds anything, never by hand."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[FindingStatus.open, FindingStatus.accepted]


class RescanResponse(BaseModel):
    id: UUID
    status: RescanStatus
    trigger: RescanTrigger
    documents_total: int
    documents_scanned: int
    documents_failed: int
    restart_requested: bool
    created_at: datetime
    finished_at: datetime | None


class DetectorFindings(BaseModel):
    detector_id: UUID
    name: str
    kind: ContentDetectorKind
    findings: int
    over_shared: int


class CollectionFindings(BaseModel):
    collection_id: UUID
    name: str
    documents: int


class DataScanInsightsResponse(BaseModel):
    """Open findings only; ``documents_*`` count indexed documents, except
    ``documents_failed``: those that the last complete rescan could not scan to the end
    (null before the first one)."""

    generated_at: datetime
    documents_total: int
    documents_scanned: int
    documents_restricted: int
    documents_over_shared: int
    documents_failed: int | None
    oldest_scan_at: datetime | None
    last_full_scan_at: datetime | None
    active_rescan: RescanResponse | None
    by_detector: list[DetectorFindings]
    # The 20 collections with the most affected documents.
    by_collection: list[CollectionFindings]
