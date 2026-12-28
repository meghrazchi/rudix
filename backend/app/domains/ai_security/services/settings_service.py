"""Reads and changes an organization's AI Protect retention (D29); the caller commits."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.ai_security.errors import ConflictError
from app.domains.ai_security.schemas.settings import (
    AiSecuritySettingsRequest,
    AiSecuritySettingsResponse,
    MonitoringNoticeResponse,
)
from app.models.ai_activity import OrgAiSecuritySettings


class AiSecuritySettingsService:
    def __init__(self, audit: AuditLogService | None = None) -> None:
        self._audit = audit or AuditLogService()
        self._flags = FeatureFlagService()

    async def _row(
        self, session: AsyncSession, organization_id: UUID
    ) -> OrgAiSecuritySettings | None:
        stmt = select(OrgAiSecuritySettings).where(
            OrgAiSecuritySettings.organization_id == organization_id
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def get(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> AiSecuritySettingsResponse:
        row = await self._row(session, organization_id)
        event_days = row.event_retention_days if row else None
        issue_days = row.issue_retention_days if row else None
        return AiSecuritySettingsResponse(
            monitoring_enabled=await self._flags.is_enabled(
                session, organization_id=organization_id, flag_name="ai_security_monitoring"
            ),
            event_retention_days=event_days or settings.ai_security_event_retention_days,
            issue_retention_days=issue_days or settings.ai_security_issue_retention_days,
            event_retention_is_default=event_days is None,
            issue_retention_is_default=issue_days is None,
            show_monitoring_notice=row.show_monitoring_notice if row else True,
        )

    async def notice(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> MonitoringNoticeResponse:
        current = await self.get(session, organization_id=organization_id)
        show = current.monitoring_enabled and current.show_monitoring_notice
        return MonitoringNoticeResponse(
            show=show, event_retention_days=current.event_retention_days if show else None
        )

    async def update(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        payload: AiSecuritySettingsRequest,
        request_id: str | None,
    ) -> AiSecuritySettingsResponse:
        row = await self._row(session, organization_id)
        try:
            async with session.begin_nested():
                if row is None:
                    row = OrgAiSecuritySettings(organization_id=organization_id)
                    session.add(row)
                row.event_retention_days = payload.event_retention_days
                row.issue_retention_days = payload.issue_retention_days
                row.show_monitoring_notice = payload.show_monitoring_notice
                row.updated_by_id = user_id
        except IntegrityError as exc:
            raise ConflictError(
                "settings_changed", "The settings changed at the same time; try again"
            ) from exc
        await self._audit.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action="ai_security.settings.updated",
            resource_type="organization",
            resource_id=organization_id,
            request_id=request_id,
            metadata=payload.model_dump(),
        )
        return await self.get(session, organization_id=organization_id)
