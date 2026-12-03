"""Owner workflow for an organization's own Langfuse project (1.1.0, R11-10).

Exists only while ``LANGFUSE_ORG_PROJECTS_ENABLED`` is on (else ``not_found``, ``404``). A
write commits the row and its audit entry together, then drops this process's trace client
for the organization (other processes reload within ``LANGFUSE_ORG_SETTINGS_CACHE_SECONDS``).
Two first-time writes racing for one organization meet the unique index; the loser gets a safe
``conflict`` (``409``) and may retry.
Audit metadata holds the host, version, redaction mode, and sample rate; never a key.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.langfuse_org_pool import org_langfuse_pool
from app.core.logging import get_logger
from app.domains.admin import audit_events
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.model_provider.schemas.observability import (
    ObservabilitySettingsRequest,
    ObservabilitySettingsResponse,
)
from app.domains.model_provider.services import observability_settings as service
from app.domains.model_provider.services.credential_service import CredentialRequestError
from app.models.observability_settings import OrgObservabilitySettings

logger = get_logger("model_provider.observability")

_audit = AuditLogService()


def _metadata(row: OrgObservabilitySettings) -> dict[str, Any]:
    return {
        "host": row.langfuse_host,
        "version": row.version,
        "redaction_mode": row.langfuse_redaction_mode,
        "sample_rate": float(row.langfuse_sample_rate),
    }


async def get_settings(
    session: AsyncSession, *, organization_id: UUID
) -> ObservabilitySettingsResponse:
    service.require_enabled()
    return service.to_response(await service.get_row(session, organization_id))


async def set_settings(
    session: AsyncSession,
    *,
    organization_id: UUID,
    body: ObservabilitySettingsRequest,
    actor_user_id: UUID | None,
    request_id: str | None = None,
    host_check: Callable[[str], Any] | None = None,
) -> ObservabilitySettingsResponse:
    service.require_enabled()
    try:
        row = await service.store(
            session,
            organization_id=organization_id,
            body=body,
            actor_user_id=actor_user_id,
            host_check=host_check or service.check_host,
        )
        await _audit.record(
            session,
            organization_id=organization_id,
            user_id=actor_user_id,
            action=audit_events.MODEL_OBSERVABILITY_SET,
            resource_type="model_observability",
            resource_id=row.id,
            request_id=request_id,
            metadata=_metadata(row),
        )
        await session.refresh(row)
        response = service.to_response(row)
        await session.commit()
    except IntegrityError:
        # A concurrent first write for this organization won the unique index.
        await session.rollback()
        raise CredentialRequestError("conflict", status_code=409) from None
    org_langfuse_pool.drop(organization_id)
    logger.info(
        "model_observability.stored", organization_id=str(organization_id), version=row.version
    )
    return response


async def remove_settings(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID | None,
    request_id: str | None = None,
) -> None:
    service.require_enabled()
    row = await service.remove(session, organization_id=organization_id)
    await _audit.record(
        session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action=audit_events.MODEL_OBSERVABILITY_REMOVED,
        resource_type="model_observability",
        resource_id=row.id,
        request_id=request_id,
        metadata=_metadata(row),
    )
    await session.commit()
    org_langfuse_pool.drop(organization_id)
    logger.info("model_observability.removed", organization_id=str(organization_id))
