"""Request and response contracts of the reference review endpoints (R14-05)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

ReferenceStatusFilter = Literal["pending", "resolved", "approved", "rejected"]


class ReferenceCandidate(BaseModel):
    """One reference found in a document's text. No document text, only the matched anchor."""

    id: UUID
    status: ReferenceStatusFilter
    match_kind: str
    confidence: float
    candidate_count: int
    anchor: str | None
    page_number: int | None
    source_document_id: UUID
    source_filename: str | None
    target_document_id: UUID
    target_filename: str | None
    reviewed_at: datetime | None
    created_at: datetime


class ReferenceCandidateList(BaseModel):
    items: list[ReferenceCandidate]
    total: int
    limit: int
    offset: int


class ReferenceDecisionRequest(BaseModel):
    decision: Literal["approve", "reject"]


class ReferenceDecisionResponse(BaseModel):
    """The decided candidate and how many sibling candidates the decision closed."""

    candidate: ReferenceCandidate
    closed_siblings: int = Field(ge=0)
