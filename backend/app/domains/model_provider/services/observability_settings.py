"""An organization's own Langfuse project (1.1.0, R11-10, decision D3).

The host must use ``https``, name a host on ``LANGFUSE_ORG_ALLOWED_HOSTS`` (exact match), and
resolve only to public addresses (the F166/C1 egress guard). The DNS check runs when the
project is stored; the allowlist is checked again whenever a client is built, so removing a
host from the list stops traces to it.

Both Langfuse keys are encrypted with the model credential key ring. The loader used by the
trace client pool (``load_org_langfuse_config``) reads the row in a session bound to the
organization, so row-level security applies.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.egress_guard import EgressBlockedError, check_url_syntax, resolve_checked_target
from app.core.langfuse_org_pool import OrgLangfuseConfig, effective_settings
from app.core.logging import get_logger
from app.core.settings.enums import LangfuseRedactionMode
from app.core.settings.model_credentials import allowed_host_set
from app.db.tenant_context import tenant_context_scope
from app.domains.model_provider.repositories.observability_repository import (
    ObservabilitySettingsRepository,
)
from app.domains.model_provider.schemas.observability import (
    ObservabilityEffectiveSettings,
    ObservabilitySettingsRequest,
    ObservabilitySettingsResponse,
)
from app.domains.model_provider.services.credential_service import CredentialRequestError
from app.models.observability_settings import OrgObservabilitySettings
from app.shared.crypto.credential_cipher import CredentialCipher, CredentialEncryptionError

logger = get_logger("model_provider.observability")

_repository = ObservabilitySettingsRepository()


class LangfuseHostNotAllowedError(ValueError):
    code = "host_not_allowed"


def require_enabled() -> None:
    if not settings.langfuse_org_projects_enabled:
        raise CredentialRequestError("not_found", status_code=404)


def _hostname(url: str) -> str:
    return (urlsplit(url).hostname or "").strip().rstrip(".").lower()


def check_host_syntax(url: str) -> str:
    """The URL without a trailing slash when syntax and allowlist accept it (no DNS)."""
    try:
        check_url_syntax(url, target="langfuse", require_https=True)
    except EgressBlockedError:
        raise LangfuseHostNotAllowedError() from None
    if _hostname(url) not in allowed_host_set(settings.langfuse_org_allowed_hosts):
        raise LangfuseHostNotAllowedError()
    return url.rstrip("/")


async def check_host(url: str) -> str:
    """``check_host_syntax`` plus resolution: every address must be public."""
    checked = check_host_syntax(url)
    try:
        await resolve_checked_target(checked, target="langfuse", require_https=True)
    except EgressBlockedError:
        raise LangfuseHostNotAllowedError() from None
    return checked


def _cipher() -> CredentialCipher:
    try:
        return CredentialCipher.for_model_credentials()
    except CredentialEncryptionError:
        raise CredentialRequestError("encryption_unavailable", status_code=503) from None


def _config(row: OrgObservabilitySettings, public_key: str, secret_key: str) -> OrgLangfuseConfig:
    return OrgLangfuseConfig(
        host=row.langfuse_host,
        public_key=public_key,
        secret_key=SecretStr(secret_key),
        redaction_mode=LangfuseRedactionMode(row.langfuse_redaction_mode),
        sample_rate=float(row.langfuse_sample_rate),
        capture_input_output=bool(row.langfuse_capture_input_output),
        version=str(row.version),
    )


def to_response(row: OrgObservabilitySettings | None) -> ObservabilitySettingsResponse:
    if row is None:
        return ObservabilitySettingsResponse(enabled=True, configured=False)
    redaction, sample_rate, capture = effective_settings(_config(row, "", ""))
    return ObservabilitySettingsResponse(
        enabled=True,
        configured=True,
        host=row.langfuse_host,
        public_key_last4=row.public_key_last4,
        redaction_mode=row.langfuse_redaction_mode,  # type: ignore[arg-type]
        sample_rate=float(row.langfuse_sample_rate),
        capture_input_output=bool(row.langfuse_capture_input_output),
        version=row.version,
        updated_at=row.updated_at,
        effective=ObservabilityEffectiveSettings(
            redaction_mode=redaction.value,  # type: ignore[arg-type]
            sample_rate=sample_rate,
            capture_input_output=capture,
        ),
    )


async def get_row(session: AsyncSession, organization_id: UUID) -> OrgObservabilitySettings | None:
    return await _repository.get(session, organization_id=organization_id)


async def store(
    session: AsyncSession,
    *,
    organization_id: UUID,
    body: ObservabilitySettingsRequest,
    actor_user_id: UUID | None,
    host_check: Callable[[str], Any] = check_host,
) -> OrgObservabilitySettings:
    """Create or replace the organization's project (not committed)."""
    try:
        host = await host_check(body.host)
    except LangfuseHostNotAllowedError:
        raise CredentialRequestError("host_not_allowed", status_code=422) from None
    cipher = _cipher()
    public_key = body.public_key.get_secret_value()
    encrypted_public = cipher.encrypt(public_key)
    encrypted_secret = cipher.encrypt(body.secret_key.get_secret_value())
    row = await _repository.get(session, organization_id=organization_id)
    if row is None:
        row = OrgObservabilitySettings(organization_id=organization_id, version=1)
    else:
        row.version = int(row.version) + 1
    row.langfuse_host = host
    row.encrypted_langfuse_public_key = encrypted_public.ciphertext
    row.encrypted_langfuse_secret_key = encrypted_secret.ciphertext
    row.encryption_key_id = encrypted_secret.key_id
    row.encryption_algorithm = encrypted_secret.algorithm
    row.public_key_last4 = public_key[-4:]
    row.langfuse_redaction_mode = body.redaction_mode
    row.langfuse_sample_rate = body.sample_rate
    row.langfuse_capture_input_output = body.capture_input_output
    row.updated_by_id = actor_user_id
    await _repository.save(session, row)
    return row


async def remove(session: AsyncSession, *, organization_id: UUID) -> OrgObservabilitySettings:
    """Delete the organization's project (not committed); ``not_found`` when none."""
    row = await _repository.get(session, organization_id=organization_id)
    if row is None:
        raise CredentialRequestError("not_found", status_code=404)
    await _repository.delete(session, row)
    return row


def _default_session_factory() -> Any:
    from app.db.session import SessionLocal

    return SessionLocal


@asynccontextmanager
async def _org_session(
    organization_id: UUID, session_factory: Callable[[], Any] | None
) -> AsyncIterator[AsyncSession]:
    factory = session_factory or _default_session_factory()
    with tenant_context_scope(organization_id):
        async with factory() as session:
            session.info["organization_id"] = organization_id
            yield session


async def load_org_langfuse_config(
    organization_id: UUID, *, session_factory: Callable[[], Any] | None = None
) -> OrgLangfuseConfig | None:
    """The organization's project, decrypted; None when there is none, its host left the
    allowlist, or its keys cannot be decrypted (logged without detail)."""
    async with _org_session(organization_id, session_factory) as session:
        row = await _repository.get(session, organization_id=organization_id)
    if row is None:
        return None
    try:
        check_host_syntax(row.langfuse_host)
    except LangfuseHostNotAllowedError:
        logger.warning("langfuse_org.host_not_allowed", organization_id=str(organization_id))
        return None
    try:
        cipher = CredentialCipher.for_model_credentials()
        public_key = cipher.decrypt(row.encrypted_langfuse_public_key, key_id=row.encryption_key_id)
        secret_key = cipher.decrypt(row.encrypted_langfuse_secret_key, key_id=row.encryption_key_id)
    except CredentialEncryptionError as exc:
        logger.warning(
            "langfuse_org.decrypt_failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        return None
    return _config(row, public_key, secret_key)
