"""Organization model keys: set, rotate, verify, revoke, history, policy (1.1.0, R11-09).

Methods flush and never commit; the application layer owns the transaction, the audit rows,
the client-cache drop, and the owner emails. The plaintext key only exists in the request
model, the verification call, and the cipher; it is never logged or returned.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.model_provider.repositories.credential_repository import (
    ProviderCredentialRepository,
)
from app.domains.model_provider.schemas.credentials import (
    ModelCredentialEventItem,
    ModelCredentialEventsResponse,
    ModelCredentialListResponse,
    ModelCredentialSetRequest,
    ModelCredentialSummary,
)
from app.domains.model_provider.services import credential_verifier
from app.domains.model_provider.services.base_url_policy import (
    BaseUrlNotAllowedError,
    check_base_url,
)
from app.domains.model_provider.services.credential_verifier import VerificationResult
from app.models.model_provider_settings import OrgModelProviderSettings
from app.models.provider_credential import OrgProviderCredential
from app.shared.crypto.credential_cipher import (
    CredentialCipher,
    CredentialEncryptionError,
)

FINGERPRINT_PREFIX_LENGTH = 8
Verifier = Callable[[str, str, str | None], Awaitable[VerificationResult]]

_repository = ProviderCredentialRepository()


class CredentialRequestError(Exception):
    """A refused request; ``code`` (and ``reason``) are safe to return."""

    def __init__(self, code: str, *, status_code: int, reason: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.reason = reason


@dataclass(frozen=True)
class SetResult:
    outcome: str
    row: OrgProviderCredential


@dataclass(frozen=True)
class VerifyResult:
    row: OrgProviderCredential
    result: VerificationResult
    marked_invalid: bool


def fingerprint_prefix(fingerprint: str | None) -> str | None:
    return fingerprint[:FINGERPRINT_PREFIX_LENGTH] if fingerprint else None


def summary(row: OrgProviderCredential) -> ModelCredentialSummary:
    return ModelCredentialSummary(
        provider=row.provider,  # type: ignore[arg-type]
        label=row.label,
        last4=row.secret_last4,
        status=row.status,  # type: ignore[arg-type]
        base_url=row.base_url,
        last_verified_at=row.last_verified_at,
        last_used_at=row.last_used_at,
        last_error_code=row.last_error_code,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _provider_settings(
    session: AsyncSession, organization_id: UUID
) -> OrgModelProviderSettings | None:
    stmt = select(OrgModelProviderSettings).where(
        OrgModelProviderSettings.organization_id == organization_id
    )
    return (await session.execute(stmt)).scalar_one_or_none()


async def own_keys_only(session: AsyncSession, organization_id: UUID) -> bool:
    row = await _provider_settings(session, organization_id)
    return bool(row is not None and row.own_keys_only)


async def list_credentials(
    session: AsyncSession, *, organization_id: UUID
) -> ModelCredentialListResponse:
    rows = await _repository.list_for_org(session, organization_id=organization_id)
    return ModelCredentialListResponse(
        items=[summary(row) for row in rows],
        own_keys_only=await own_keys_only(session, organization_id),
        platform_key_fallback_enabled=settings.platform_key_fallback_enabled,
    )


def _cipher() -> CredentialCipher:
    try:
        return CredentialCipher.for_model_credentials()
    except CredentialEncryptionError:
        raise CredentialRequestError("encryption_unavailable", status_code=503) from None


def _same_key(cipher: CredentialCipher, row: OrgProviderCredential, api_key: str) -> bool:
    try:
        return cipher.fingerprint(api_key, key_id=row.encryption_key_id) == row.secret_fingerprint
    except CredentialEncryptionError:
        return False


async def set_credential(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str,
    body: ModelCredentialSetRequest,
    actor_user_id: UUID | None,
    verifier: Verifier | None = None,
) -> SetResult:
    """Verify the key, then store it (``set``), replace it (``rotated``), or keep the same
    key and update its label (``unchanged``). A key that fails verification is not stored."""
    base_url = None
    if body.base_url is not None:
        try:
            base_url = await check_base_url(body.base_url)
        except BaseUrlNotAllowedError as exc:
            raise CredentialRequestError(exc.code, status_code=422) from None
    cipher = _cipher()
    api_key = body.api_key.get_secret_value()
    verify = verifier or credential_verifier.verify_key
    verification = await verify(provider, api_key, base_url)
    if not verification.ok:
        raise CredentialRequestError(
            "verification_failed", status_code=422, reason=verification.reason
        )

    existing = await _repository.get_live(
        session, organization_id=organization_id, provider=provider
    )
    if (
        existing is not None
        and existing.base_url == base_url
        and _same_key(cipher, existing, api_key)
    ):
        existing.label = body.label
        existing.updated_by_id = actor_user_id
        await _repository.mark_verified(session, existing)
        await _repository.add_event(
            session, row=existing, event_type="verified", actor_user_id=actor_user_id
        )
        return SetResult(outcome="unchanged", row=existing)

    encrypted = cipher.encrypt(api_key)
    if existing is not None:
        row = await _repository.rotate(
            session,
            existing,
            label=body.label,
            encrypted_secret=encrypted.ciphertext,
            encryption_key_id=encrypted.key_id,
            encryption_algorithm=encrypted.algorithm,
            secret_fingerprint=encrypted.fingerprint,
            secret_last4=api_key[-4:],
            base_url=base_url,
            actor_user_id=actor_user_id,
        )
        outcome = "rotated"
    else:
        row = await _repository.create(
            session,
            organization_id=organization_id,
            provider=provider,
            label=body.label,
            encrypted_secret=encrypted.ciphertext,
            encryption_key_id=encrypted.key_id,
            encryption_algorithm=encrypted.algorithm,
            secret_fingerprint=encrypted.fingerprint,
            secret_last4=api_key[-4:],
            base_url=base_url,
            actor_user_id=actor_user_id,
        )
        outcome = "set"
    await _repository.mark_verified(session, row)
    await _repository.add_event(session, row=row, event_type=outcome, actor_user_id=actor_user_id)
    return SetResult(outcome=outcome, row=row)


async def _probe_stored(
    row: OrgProviderCredential, provider: str, verifier: Verifier | None
) -> VerificationResult:
    if row.base_url is not None:
        try:
            await check_base_url(row.base_url)
        except BaseUrlNotAllowedError as exc:
            return VerificationResult(ok=False, reason=exc.code)
    try:
        api_key = CredentialCipher.for_model_credentials().decrypt(
            row.encrypted_secret, key_id=row.encryption_key_id
        )
    except CredentialEncryptionError:
        return VerificationResult(ok=False, reason="credential_unavailable")
    verify = verifier or credential_verifier.verify_key
    return await verify(provider, api_key, row.base_url)


async def verify_stored(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str,
    actor_user_id: UUID | None,
    verifier: Verifier | None = None,
) -> VerifyResult:
    """Re-verify the stored key. Success makes it ``active``; a rejected key becomes
    ``invalid``; other failures (quota, network, a base URL no longer allowed) only record
    the reason. The stored base URL is checked again (allowlist and DNS) before the key is
    decrypted, so a host removed from the allowlist or now resolving to a private address
    never receives it."""
    row = await _repository.get_live_with_secret(
        session, organization_id=organization_id, provider=provider
    )
    if row is None:
        raise CredentialRequestError("not_found", status_code=404)
    verification = await _probe_stored(row, provider, verifier)
    if verification.ok:
        await _repository.mark_verified(session, row)
        await _repository.add_event(
            session, row=row, event_type="verified", actor_user_id=actor_user_id
        )
        return VerifyResult(row=row, result=verification, marked_invalid=False)
    reason = verification.reason or "provider_error"
    marked_invalid = reason == "invalid_key" and row.status == "active"
    if reason == "invalid_key":
        await _repository.mark_invalid(session, row, error_code=reason)
    else:
        row.last_error_code = reason
        await session.flush()
    await _repository.add_event(
        session,
        row=row,
        event_type="verification_failed",
        actor_user_id=actor_user_id,
        error_code=reason,
    )
    return VerifyResult(row=row, result=verification, marked_invalid=marked_invalid)


async def revoke_credential(
    session: AsyncSession, *, organization_id: UUID, provider: str, actor_user_id: UUID | None
) -> OrgProviderCredential:
    row = await _repository.get_live(session, organization_id=organization_id, provider=provider)
    if row is None:
        raise CredentialRequestError("not_found", status_code=404)
    await _repository.revoke(session, row, actor_user_id=actor_user_id)
    await _repository.add_event(session, row=row, event_type="revoked", actor_user_id=actor_user_id)
    return row


async def list_events(
    session: AsyncSession,
    *,
    organization_id: UUID,
    provider: str | None,
    limit: int,
    offset: int,
) -> ModelCredentialEventsResponse:
    rows = await _repository.list_events(
        session, organization_id=organization_id, provider=provider, limit=limit + 1, offset=offset
    )
    items = [
        ModelCredentialEventItem(
            id=row.id,
            provider=row.provider,  # type: ignore[arg-type]
            event_type=row.event_type,
            version=row.version,
            fingerprint_prefix=fingerprint_prefix(row.secret_fingerprint),
            actor_user_id=row.actor_user_id,
            error_code=row.error_code,
            created_at=row.created_at,
        )
        for row in rows[:limit]
    ]
    return ModelCredentialEventsResponse(
        items=items, limit=limit, offset=offset, has_more=len(rows) > limit
    )


async def set_own_keys_only(
    session: AsyncSession, *, organization_id: UUID, value: bool, actor_user_id: UUID | None
) -> bool:
    """Store the policy; returns the previous value."""
    row = await _provider_settings(session, organization_id)
    if row is None:
        session.add(
            OrgModelProviderSettings(
                organization_id=organization_id,
                disabled_models=[],
                own_keys_only=value,
                version=1,
                updated_by_id=actor_user_id,
            )
        )
        await session.flush()
        return False
    previous = bool(row.own_keys_only)
    if previous != value:
        row.own_keys_only = value
        row.version = (row.version or 1) + 1
        row.updated_by_id = actor_user_id
        await session.flush()
    return previous
