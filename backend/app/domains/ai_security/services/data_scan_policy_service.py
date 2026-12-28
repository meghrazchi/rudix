"""Data scan policies: create, change, list (R19-06)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai_security.errors import AiSecurityError, ConflictError, NotFoundError
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.repositories.data_scan import DataScanPolicyRepository
from app.domains.ai_security.schemas.data_scan import (
    DataScanPolicyCreateRequest,
    DataScanPolicyFields,
    DataScanPolicyResponse,
    DataScanPolicyUpdateRequest,
)
from app.models.ai_content import DataScanPolicy


def policy_response(row: DataScanPolicy) -> DataScanPolicyResponse:
    return DataScanPolicyResponse.model_validate(row, from_attributes=True)


class DataScanPolicyService:
    def __init__(
        self,
        repository: DataScanPolicyRepository | None = None,
        detectors: ContentDetectorRepository | None = None,
        audit: AuditLogService | None = None,
    ) -> None:
        self._repository = repository or DataScanPolicyRepository()
        self._detectors = detectors or ContentDetectorRepository()
        self._audit = audit or AuditLogService()

    async def list_policies(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> list[DataScanPolicyResponse]:
        rows = await self._repository.list_all(
            session,
            organization_id=organization_id,
            limit=settings.ai_security_max_data_scan_policies,
        )
        return [policy_response(row) for row in rows]

    async def uses_detector(
        self, session: AsyncSession, *, organization_id: UUID, detector_id: UUID
    ) -> bool:
        rows = await self._repository.list_all(
            session,
            organization_id=organization_id,
            limit=settings.ai_security_max_data_scan_policies,
            only_enabled=True,
        )
        return any(str(detector_id) in row.detector_ids for row in rows)

    async def create_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        payload: DataScanPolicyCreateRequest,
        request_id: str | None,
    ) -> DataScanPolicyResponse:
        count = await self._repository.count(session, organization_id=organization_id)
        if count >= settings.ai_security_max_data_scan_policies:
            raise ConflictError("policy_limit", "The policy limit is reached")
        row = DataScanPolicy(organization_id=organization_id, version=1, created_by_id=user_id)
        return await self._write(session, row, payload, user_id, "created", request_id)

    async def update_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        policy_id: UUID,
        payload: DataScanPolicyUpdateRequest,
        request_id: str | None,
    ) -> DataScanPolicyResponse:
        row = await self._repository.lock(
            session, organization_id=organization_id, policy_id=policy_id
        )
        if row is None:
            raise NotFoundError("policy_not_found", "Policy not found")
        if payload.version != row.version:
            raise ConflictError("policy_changed", "The policy was changed; load it again")
        row.version += 1
        return await self._write(session, row, payload, user_id, "updated", request_id)

    async def _check_ids(
        self, session: AsyncSession, organization_id: UUID, payload: DataScanPolicyFields
    ) -> None:
        detectors = await self._detectors.list_all(
            session,
            organization_id=organization_id,
            limit=settings.ai_security_max_content_detectors,
        )
        for code, wanted, known in (
            ("unknown_detector", payload.detector_ids, {row.id for row in detectors}),
            (
                "unknown_collection",
                payload.collection_ids,
                await self._repository.known_collections(
                    session, organization_id=organization_id, ids=payload.collection_ids
                ),
            ),
            (
                "unknown_source",
                payload.source_ids,
                await self._repository.known_sources(
                    session, organization_id=organization_id, ids=payload.source_ids
                ),
            ),
        ):
            if not known.issuperset(wanted):
                raise AiSecurityError(code, "A detector, collection, or source does not exist")

    async def _write(
        self,
        session: AsyncSession,
        row: DataScanPolicy,
        payload: DataScanPolicyFields,
        user_id: UUID,
        verb: str,
        request_id: str | None,
    ) -> DataScanPolicyResponse:
        await self._check_ids(session, row.organization_id, payload)
        try:
            async with session.begin_nested():
                row.name = payload.name
                row.enabled = payload.enabled
                row.detector_ids = [str(item) for item in payload.detector_ids]
                row.scope = payload.scope.value
                row.collection_ids = [str(item) for item in payload.collection_ids]
                row.source_ids = [str(item) for item in payload.source_ids]
                row.action = payload.action.value
                row.min_findings = payload.min_findings
                row.min_confidence = payload.min_confidence.value
                row.updated_by_id = user_id
                session.add(row)
        except IntegrityError as exc:
            raise ConflictError("policy_exists", "A policy with this name exists") from exc
        await session.refresh(row)
        await self._audit.record(
            session,
            organization_id=row.organization_id,
            user_id=user_id,
            action=f"ai_security.data_scan_policy.{verb}",
            resource_type="data_scan_policy",
            resource_id=row.id,
            request_id=request_id,
            metadata={
                "enabled": row.enabled,
                "action": row.action,
                "scope": row.scope,
                "detector_ids": row.detector_ids,
                "min_findings": row.min_findings,
                "min_confidence": row.min_confidence,
                "version": row.version,
            },
        )
        return policy_response(row)
