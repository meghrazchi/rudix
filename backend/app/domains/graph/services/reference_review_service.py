"""Admin review of reference candidates (R14-05, the F138 review pattern).

Listing and deciding are scoped to the caller's organization; a candidate of another
organization is simply not found. Approving a candidate turns it into a ``REFERENCES`` edge
(confidence at least ``APPROVED_CONFIDENCE``) and rejects the other pending targets of the
same mention; rejecting keeps the mention out of later scans. The caller commits and queues
the relation sync of ``affected_documents`` (the source document: the edge touches it).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.graph.repositories.document_reference_repository import (
    DocumentReferenceRepository,
)
from app.domains.graph.schemas.document_references import (
    ReferenceCandidate,
    ReferenceCandidateList,
)
from app.domains.graph.services.reference_resolution import APPROVED_CONFIDENCE
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES
from app.models.document import Document
from app.models.document_reference import DocumentReference


class ReferenceNotFoundError(LookupError):
    """The candidate does not exist in the organization."""


class ReferenceAlreadyDecidedError(ValueError):
    """The candidate is not pending."""


@dataclass(frozen=True)
class DecisionResult:
    candidate: ReferenceCandidate
    closed_siblings: int
    affected_documents: tuple[UUID, ...]


async def _names(
    session: AsyncSession, organization_id: UUID, rows: list[DocumentReference]
) -> dict[UUID, str]:
    ids = {r.source_document_id for r in rows} | {r.target_document_id for r in rows}
    if not ids:
        return {}
    found = await session.execute(
        select(Document.id, Document.filename).where(
            Document.organization_id == organization_id, Document.id.in_(ids)
        )
    )
    return {doc_id: name for doc_id, name in found.all()}


def _candidate(row: DocumentReference, names: dict[UUID, str]) -> ReferenceCandidate:
    return ReferenceCandidate(
        id=row.id,
        status=row.status,  # type: ignore[arg-type]
        match_kind=row.match_kind,
        confidence=row.confidence,
        candidate_count=row.candidate_count,
        anchor=row.anchor,
        page_number=row.page_number,
        source_document_id=row.source_document_id,
        source_filename=names.get(row.source_document_id),
        target_document_id=row.target_document_id,
        target_filename=names.get(row.target_document_id),
        reviewed_at=row.reviewed_at,
        created_at=row.created_at,
    )


class ReferenceReviewService:
    def __init__(self, repository: DocumentReferenceRepository | None = None) -> None:
        self._repository = repository or DocumentReferenceRepository()

    async def list_candidates(
        self,
        session: AsyncSession,
        organization_id: UUID,
        *,
        status: str | None,
        limit: int,
        offset: int,
    ) -> ReferenceCandidateList:
        rows, total = await self._repository.list_for_review(
            session,
            organization_id,
            status=status,
            limit=limit,
            offset=offset,
            inactive=INACTIVE_STATUSES,
        )
        names = await _names(session, organization_id, rows)
        return ReferenceCandidateList(
            items=[_candidate(row, names) for row in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def decide(
        self,
        session: AsyncSession,
        organization_id: UUID,
        reference_id: UUID,
        *,
        approve: bool,
        reviewer_id: UUID | None,
    ) -> DecisionResult:
        row = await self._repository.get(
            session, organization_id, reference_id, inactive=INACTIVE_STATUSES
        )
        if row is None:
            raise ReferenceNotFoundError
        if row.status != "pending":
            raise ReferenceAlreadyDecidedError
        changed = await self._repository.decide(
            session,
            row,
            approve=approve,
            reviewer_id=reviewer_id,
            approved_confidence=APPROVED_CONFIDENCE,
        )
        names = await _names(session, organization_id, changed)
        return DecisionResult(_candidate(row, names), len(changed) - 1, (row.source_document_id,))
