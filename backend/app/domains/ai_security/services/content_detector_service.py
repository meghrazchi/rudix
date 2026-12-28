"""Content detector administration (R19-05). Callers commit; audit rows join them."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)
from app.domains.ai_security.content.configs import checked_config
from app.domains.ai_security.content.engine import DetectorSpec
from app.domains.ai_security.errors import AiSecurityError, ConflictError, NotFoundError
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.schemas.content import (
    ContentDetectorListResponse,
    ContentDetectorResponse,
    DetectorCreateRequest,
    DetectorFields,
    DetectorUpdateRequest,
)
from app.models.ai_content import ContentDetector, ContentDetectorKind


def spec_of(row: ContentDetector) -> DetectorSpec:
    return DetectorSpec(
        id=row.id,
        kind=ContentDetectorKind(row.kind),
        name=row.name,
        version=row.version,
        config=dict(row.config),
        blocks_answers=row.blocks_answers,
    )


def detector_response(row: ContentDetector) -> ContentDetectorResponse:
    return ContentDetectorResponse.model_validate(row, from_attributes=True)


def _not_found() -> NotFoundError:
    return NotFoundError("detector_not_found", "Detector not found")


class ContentDetectorService:
    def __init__(
        self,
        repository: ContentDetectorRepository | None = None,
        audit: AuditLogService | None = None,
        answer_policies: AiResponsePolicyRepository | None = None,
    ) -> None:
        self._repository = repository or ContentDetectorRepository()
        self._audit = audit or AuditLogService()
        self._answer_policies = answer_policies or AiResponsePolicyRepository()

    async def list_detectors(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> ContentDetectorListResponse:
        await self._repository.ensure_builtin(session, organization_id=organization_id)
        rows = await self._repository.list_all(
            session,
            organization_id=organization_id,
            limit=settings.ai_security_max_content_detectors,
        )
        return ContentDetectorListResponse(items=[detector_response(row) for row in rows])

    async def spec(
        self, session: AsyncSession, *, organization_id: UUID, detector_id: UUID
    ) -> DetectorSpec:
        row = await self._repository.get(
            session, organization_id=organization_id, detector_id=detector_id
        )
        if row is None:
            raise _not_found()
        return spec_of(row)

    async def create_detector(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        payload: DetectorCreateRequest,
        request_id: str | None,
    ) -> ContentDetectorResponse:
        if payload.kind is ContentDetectorKind.builtin_pii:
            raise AiSecurityError(
                "builtin_detector", "The built-in detector exists already and cannot be added"
            )
        converted = payload.converted_from_blocked_topic
        if converted is not None:
            await self._check_blocked_topic(session, organization_id, payload.kind, converted)
        config = await self._checked(payload.kind, payload)
        count = await self._repository.count(session, organization_id=organization_id)
        # The built-in row may not exist yet and always keeps its place.
        if count >= settings.ai_security_max_content_detectors - 1:
            raise ConflictError("detector_limit", "The detector limit is reached")
        row = ContentDetector(
            organization_id=organization_id,
            kind=payload.kind.value,
            version=1,
            created_by_id=user_id,
        )
        await self._write(
            session,
            row,
            payload,
            config,
            user_id,
            blocks_answers=payload.blocks_answers or converted is not None,
        )
        await self._record(session, row, user_id, "created", request_id, converted is not None)
        return detector_response(row)

    async def update_detector(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        detector_id: UUID,
        payload: DetectorUpdateRequest,
        request_id: str | None,
    ) -> ContentDetectorResponse:
        # The kind never changes, so the check needs no lock.
        known = await self.spec(session, organization_id=organization_id, detector_id=detector_id)
        config = await self._checked(known.kind, payload)
        row = await self._repository.get(
            session, organization_id=organization_id, detector_id=detector_id, lock=True
        )
        if row is None:
            raise _not_found()
        if payload.version != row.version:
            raise ConflictError("detector_changed", "The detector was changed; load it again")
        row.version += 1
        await self._write(
            session, row, payload, config, user_id, blocks_answers=payload.blocks_answers
        )
        await self._record(session, row, user_id, "updated", request_id)
        return detector_response(row)

    async def _check_blocked_topic(
        self, session: AsyncSession, organization_id: UUID, kind: ContentDetectorKind, topic: str
    ) -> None:
        policy = await self._answer_policies.get_active(session, organization_id=organization_id)
        listed = (
            [item.strip().lower() for item in (policy.blocked_topics_json or [])] if policy else []
        )
        if kind is not ContentDetectorKind.topic or topic.strip().lower() not in listed:
            raise AiSecurityError(
                "blocked_topic_not_found",
                "Only a blocked topic of the active AI response policy can become a topic detector",
            )

    @staticmethod
    async def _checked(kind: ContentDetectorKind, payload: DetectorFields) -> dict[str, Any]:
        if payload.blocks_answers and kind is not ContentDetectorKind.topic:
            raise AiSecurityError(
                "blocks_answers_needs_topic", "Only a topic detector can block answers"
            )
        return await asyncio.to_thread(checked_config, kind, payload.config)

    async def _write(
        self,
        session: AsyncSession,
        row: ContentDetector,
        payload: DetectorFields,
        config: dict[str, Any],
        user_id: UUID,
        *,
        blocks_answers: bool,
    ) -> None:
        try:
            async with session.begin_nested():
                row.name = payload.name
                row.config = config
                row.enabled = payload.enabled
                row.blocks_answers = blocks_answers
                row.updated_by_id = user_id
                session.add(row)
        except IntegrityError as exc:
            raise ConflictError("detector_exists", "A detector with this name exists") from exc
        await session.refresh(row)

    async def _record(
        self,
        session: AsyncSession,
        row: ContentDetector,
        user_id: UUID,
        verb: str,
        request_id: str | None,
        converted: bool = False,
    ) -> None:
        # Neither the pattern nor the terms nor the examples are written to the audit log.
        await self._audit.record(
            session,
            organization_id=row.organization_id,
            user_id=user_id,
            action=f"ai_security.content_detector.{verb}",
            resource_type="content_detector",
            resource_id=row.id,
            request_id=request_id,
            metadata={
                "kind": row.kind,
                "enabled": row.enabled,
                "blocks_answers": row.blocks_answers,
                "converted_from_blocked_topic": converted,
                "version": row.version,
            },
        )
