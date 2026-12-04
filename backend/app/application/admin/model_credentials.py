"""Owner workflow for organization model keys (1.1.0, R11-09).

Every operation exists only while organization keys are on for the organization
(``FEATURE_ENABLE_ORG_MODEL_CREDENTIALS`` and the F159 flag ``org_model_credentials``);
otherwise it reports ``not_found`` (``404``). A write commits the credential row, its history
event, and the audit row together; after the commit this process drops the clients built from
the previous key (other processes rebuild on their next resolution, the resolver's state cache
is versioned per organization) and every owner gets an email for a set, rotated, or removed
key. Audit metadata holds the provider, version, fingerprint prefix, and reason codes only.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.admin import audit_events
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai.providers.credential_alerts import owner_recipients, send_key_changed_alerts
from app.domains.model_provider.schemas.credentials import (
    ModelCredentialEventsResponse,
    ModelCredentialListResponse,
    ModelCredentialPolicyResponse,
    ModelCredentialSetRequest,
    ModelCredentialSetResponse,
    ModelCredentialVerifyResponse,
)
from app.domains.model_provider.services import credential_service
from app.domains.model_provider.services.credential_service import (
    CredentialRequestError,
    Verifier,
    fingerprint_prefix,
    summary,
)
from app.models.provider_credential import OrgProviderCredential

logger = get_logger("model_provider.credentials")

_audit = AuditLogService()
_SET_ACTIONS = {
    "set": audit_events.MODEL_CREDENTIAL_SET,
    "rotated": audit_events.MODEL_CREDENTIAL_ROTATED,
    "unchanged": audit_events.MODEL_CREDENTIAL_VERIFIED,
}


async def require_enabled(session: AsyncSession, organization_id: UUID) -> None:
    from app.domains.admin.services.feature_flag_service import FeatureFlagService
    from app.domains.ai.providers.credential_resolver import ORG_MODEL_CREDENTIALS_FLAG

    if not settings.feature_enable_org_model_credentials:
        raise CredentialRequestError("not_found", status_code=404)
    enabled = await FeatureFlagService().is_enabled(
        session, organization_id=organization_id, flag_name=ORG_MODEL_CREDENTIALS_FLAG
    )
    if not enabled:
        raise CredentialRequestError("not_found", status_code=404)


def _metadata(row: OrgProviderCredential, **extra: Any) -> dict[str, Any]:
    return {
        "provider": row.provider,
        "version": row.version,
        "fingerprint_prefix": fingerprint_prefix(row.secret_fingerprint),
        **extra,
    }


async def _record(
    session: AsyncSession,
    *,
    organization_id: UUID,
    actor_user_id: UUID | None,
    action: str,
    resource_id: UUID | None,
    metadata: dict[str, Any],
    request_id: str | None,
) -> None:
    await _audit.record(
        session,
        organization_id=organization_id,
        user_id=actor_user_id,
        action=action,
        resource_type="model_credential",
        resource_id=resource_id,
        request_id=request_id,
        metadata=metadata,
    )


def _drop_clients(organization_id: UUID, provider: str) -> None:
    from app.domains.ai.providers.factory import default_provider_factory

    default_provider_factory.drop_org_clients(organization_id, provider)


async def _notify_owners(
    session: AsyncSession, organization_id: UUID, provider: str, change: str
) -> None:
    """Runs after the commit: a failure here must not turn a stored change into a 500."""
    try:
        recipients = await owner_recipients(session, organization_id)
        send_key_changed_alerts(organization_id, provider, change, recipients)
    except Exception as exc:
        logger.warning(
            "model_credential.owner_alert_failed",
            organization_id=str(organization_id),
            provider=provider,
            change=change,
            error_type=type(exc).__name__,
        )


async def list_keys(session: AsyncSession, *, organization_id: UUID) -> ModelCredentialListResponse:
    await require_enabled(session, organization_id)
    return await credential_service.list_credentials(session, organization_id=organization_id)


async def set_key(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str,
    body: ModelCredentialSetRequest,
    actor_user_id: UUID | None,
    request_id: str | None = None,
    verifier: Verifier | None = None,
) -> ModelCredentialSetResponse:
    await require_enabled(session, organization_id)
    try:
        result = await credential_service.set_credential(
            session,
            organization_id=organization_id,
            provider=provider,
            body=body,
            actor_user_id=actor_user_id,
            verifier=verifier,
        )
    except IntegrityError:
        # Another owner stored a key for this provider at the same moment.
        await session.rollback()
        raise CredentialRequestError("conflict", status_code=409) from None
    except CredentialRequestError as exc:
        await session.rollback()
        if exc.code == "verification_failed":
            await _record(
                session,
                organization_id=organization_id,
                actor_user_id=actor_user_id,
                action=audit_events.MODEL_CREDENTIAL_VERIFICATION_FAILED,
                resource_id=None,
                metadata={"provider": provider, "reason": exc.reason, "stage": "set"},
                request_id=request_id,
            )
            await session.commit()
        raise
    row = result.row
    await _record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=_SET_ACTIONS[result.outcome],
        resource_id=row.id,
        metadata=_metadata(row, outcome=result.outcome),
        request_id=request_id,
    )
    await session.refresh(row)
    response = ModelCredentialSetResponse(
        outcome=result.outcome,  # type: ignore[arg-type]
        credential=summary(row),
    )
    await session.commit()
    if result.outcome != "unchanged":
        _drop_clients(organization_id, provider)
        await _notify_owners(session, organization_id, provider, result.outcome)
    logger.info(
        "model_credential.stored",
        organization_id=str(organization_id),
        provider=provider,
        outcome=result.outcome,
        version=row.version,
    )
    return response


async def verify_key(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str,
    actor_user_id: UUID | None,
    request_id: str | None = None,
    verifier: Verifier | None = None,
) -> ModelCredentialVerifyResponse:
    await require_enabled(session, organization_id)
    outcome = await credential_service.verify_stored(
        session,
        organization_id=organization_id,
        provider=provider,
        actor_user_id=actor_user_id,
        verifier=verifier,
    )
    row, verification = outcome.row, outcome.result
    if verification.ok:
        action = audit_events.MODEL_CREDENTIAL_VERIFIED
        metadata = _metadata(row)
    else:
        action = audit_events.MODEL_CREDENTIAL_VERIFICATION_FAILED
        metadata = _metadata(row, reason=verification.reason, stage="verify")
    await _record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=action,
        resource_id=row.id,
        metadata=metadata,
        request_id=request_id,
    )
    if outcome.marked_invalid:
        await _record(
            session,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=audit_events.MODEL_CREDENTIAL_MARKED_INVALID,
            resource_id=row.id,
            metadata=_metadata(row, reason=verification.reason),
            request_id=request_id,
        )
    await session.refresh(row)
    response = ModelCredentialVerifyResponse(
        verified=verification.ok,
        reason=verification.reason,  # type: ignore[arg-type]
        credential=summary(row),
    )
    await session.commit()
    if outcome.marked_invalid:
        _drop_clients(organization_id, provider)
    return response


async def revoke_key(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str,
    actor_user_id: UUID | None,
    request_id: str | None = None,
) -> None:
    await require_enabled(session, organization_id)
    row = await credential_service.revoke_credential(
        session, organization_id=organization_id, provider=provider, actor_user_id=actor_user_id
    )
    await _record(
        session,
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=audit_events.MODEL_CREDENTIAL_REVOKED,
        resource_id=row.id,
        metadata=_metadata(row),
        request_id=request_id,
    )
    await session.commit()
    _drop_clients(organization_id, provider)
    await _notify_owners(session, organization_id, provider, "revoked")
    logger.info("model_credential.revoked", organization_id=str(organization_id), provider=provider)


async def list_events(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str | None,
    limit: int,
    offset: int,
) -> ModelCredentialEventsResponse:
    await require_enabled(session, organization_id)
    return await credential_service.list_events(
        session, organization_id=organization_id, provider=provider, limit=limit, offset=offset
    )


async def set_policy(
    session: AsyncSession,
    *,
    organization_id: UUID,
    own_keys_only: bool,
    actor_user_id: UUID | None,
    request_id: str | None = None,
) -> ModelCredentialPolicyResponse:
    await require_enabled(session, organization_id)
    previous = await credential_service.set_own_keys_only(
        session, organization_id=organization_id, value=own_keys_only, actor_user_id=actor_user_id
    )
    if previous != own_keys_only:
        await _record(
            session,
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=audit_events.MODEL_CREDENTIAL_POLICY_CHANGED,
            resource_id=None,
            metadata={"own_keys_only": own_keys_only, "previous": previous},
            request_id=request_id,
        )
    await session.commit()
    return ModelCredentialPolicyResponse(
        own_keys_only=own_keys_only,
        platform_key_fallback_enabled=settings.platform_key_fallback_enabled,
    )
