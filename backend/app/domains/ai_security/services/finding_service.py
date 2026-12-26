"""Findings and insights for administrators (R19-06)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.ai_security.errors import ConflictError, NotFoundError
from app.domains.ai_security.repositories.data_scan import DataScanRunRepository
from app.domains.ai_security.repositories.findings import FindingFilters, FindingRepository
from app.domains.ai_security.schemas.data_scan import (
    CollectionFindings,
    DataScanInsightsResponse,
    DetectorFindings,
    FindingListResponse,
    FindingResponse,
    FindingUpdateRequest,
    RescanResponse,
)
from app.models.ai_content import (
    ContentDetectorKind,
    ContentFinding,
    DataScanRun,
    FindingStatus,
    RescanStatus,
)
from app.models.document import Document
from app.shared.pagination import encode_cursor, resolve_page_request, split_page, typed_keyset

FINDING_SORT = "ai_security.findings.last_seen_at.desc"
_TOP_COLLECTIONS = 20


def rescan_response(run: DataScanRun) -> RescanResponse:
    return RescanResponse.model_validate(run, from_attributes=True)


class FindingService:
    def __init__(
        self,
        repository: FindingRepository | None = None,
        runs: DataScanRunRepository | None = None,
        audit: AuditLogService | None = None,
    ) -> None:
        self._repository = repository or FindingRepository()
        self._runs = runs or DataScanRunRepository()
        self._audit = audit or AuditLogService()

    async def list_findings(
        self,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        filters: FindingFilters,
        cursor: str | None,
        limit: int,
    ) -> FindingListResponse:
        page = resolve_page_request(
            cursor=cursor, offset=0, include_total=False, sort_name=FINDING_SORT
        )
        rows = await self._repository.page(
            session,
            organization_id=organization_id,
            filters=filters,
            keyset=typed_keyset(page, datetime, UUID),
            limit=limit + 1,
        )
        shown, more = split_page(rows, limit)
        items = await self._responses(session, principal, organization_id, shown)
        last = shown[-1][0] if shown else None
        return FindingListResponse(
            items=items,
            next_cursor=encode_cursor(FINDING_SORT, [last.last_seen_at, last.id])
            if more and last is not None
            else None,
        )

    async def _responses(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        rows: Sequence[tuple[ContentFinding, str, str, Document]],
    ) -> list[FindingResponse]:
        documents = list({document.id: document for _, _, _, document in rows}.values())
        readable = {
            document.id
            for document in await filter_authorized_documents(
                session,
                principal=principal,
                organization_id=organization_id,
                documents=documents,
                action=Action.view,
                for_people=True,
            )
        }
        return [
            FindingResponse.model_validate(
                {
                    **{
                        name: getattr(finding, name)
                        for name in FindingResponse.model_fields
                        if hasattr(finding, name)
                    },
                    "document_name": document.filename if document.id in readable else None,
                    "document_restricted_from_ai": document.restricted_from_ai,
                    "detector_name": name,
                    "detector_kind": kind,
                }
            )
            for finding, name, kind, document in rows
        ]

    async def review(
        self,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        user_id: UUID,
        finding_id: UUID,
        payload: FindingUpdateRequest,
        request_id: str | None,
    ) -> FindingResponse:
        """The caller queues a scan of the document, which applies the new decision."""
        finding = await self._repository.lock(
            session, organization_id=organization_id, finding_id=finding_id
        )
        if finding is None:
            raise NotFoundError("finding_not_found", "Finding not found")
        if finding.status == FindingStatus.remediated.value:
            raise ConflictError("finding_remediated", "The document no longer has this finding")
        before = finding.status
        finding.status = payload.status.value
        finding.reviewed_by_id = user_id
        finding.reviewed_at = datetime.now(UTC)
        await session.flush()
        await self._audit.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action="ai_security.finding.reviewed",
            resource_type="content_finding",
            resource_id=finding.id,
            request_id=request_id,
            metadata={
                "document_id": str(finding.document_id),
                "detector_id": str(finding.detector_id),
                "from": before,
                "to": finding.status,
                "match_count": finding.match_count,
            },
            required=True,
        )
        rows = await self._repository.page(
            session,
            organization_id=organization_id,
            filters=FindingFilters(
                detector_id=finding.detector_id, document_id=finding.document_id
            ),
            keyset=None,
            limit=1,
        )
        return (await self._responses(session, principal, organization_id, rows))[0]

    async def insights(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> DataScanInsightsResponse:
        coverage = await self._repository.coverage(session, organization_id=organization_id)
        completed = await self._runs.latest(
            session, organization_id=organization_id, status=RescanStatus.completed.value
        )
        newest = await self._runs.latest(session, organization_id=organization_id)
        return DataScanInsightsResponse(
            generated_at=datetime.now(UTC),
            documents_total=coverage.documents,
            documents_scanned=coverage.scanned,
            documents_restricted=coverage.restricted,
            documents_over_shared=await self._repository.over_shared_documents(
                session, organization_id=organization_id
            ),
            documents_failed=completed.documents_failed if completed else None,
            oldest_scan_at=coverage.oldest_scan_at,
            last_full_scan_at=completed.finished_at if completed else None,
            active_rescan=rescan_response(newest)
            if newest is not None and newest.finished_at is None
            else None,
            by_detector=[
                DetectorFindings(
                    detector_id=item.detector_id,
                    name=item.name,
                    kind=ContentDetectorKind(item.kind),
                    findings=item.findings,
                    over_shared=item.over_shared,
                )
                for item in await self._repository.by_detector(
                    session, organization_id=organization_id
                )
            ],
            by_collection=[
                CollectionFindings(
                    collection_id=item.collection_id, name=item.name, documents=item.documents
                )
                for item in await self._repository.by_collection(
                    session, organization_id=organization_id, limit=_TOP_COLLECTIONS
                )
            ],
        )
