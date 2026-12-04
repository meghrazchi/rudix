"""Which key a model call for an organization uses (1.1.0, R11-07).

For an organization and a provider, in order:

1. the organization's ``active`` credential for the provider (``organization``);
2. else the platform key, when ``PLATFORM_KEY_FALLBACK_ENABLED`` is on and the organization
   has not set ``own_keys_only`` (``platform``);
3. else ``ProviderNotConfiguredError`` (message ``provider_not_configured``, no detail).

An ``invalid`` credential (rejected by the provider) blocks the provider until an owner sets
a new key: the call never moves silently to the platform key. Providers that take no
organization key (``local``) always use the platform configuration. The F225 governance
policy (``local_only_mode``, allow list) is checked before every resolution.

The resolution state (credential ids and versions, ``own_keys_only``, disabled models,
fallback model, governance) is cached under the organization's cache scope and invalidated
when any of those rows is written (``cache_invalidation``). The encrypted key is read only
when a client is built (``load_secret``), and every query runs in a session bound to the
organization, so row-level security applies.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr, TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.cache import OrgScope, get_or_load
from app.core.config import settings
from app.core.logging import get_logger
from app.db.tenant_context import tenant_context_scope
from app.domains.admin.schemas.governance import ProviderSecurityPolicy
from app.domains.ai.providers.context import CredentialSource, ProviderContext
from app.domains.ai.providers.credential_alerts import owner_recipients, send_key_rejected_alerts
from app.domains.ai.providers.errors import ProviderNotConfiguredError
from app.domains.model_provider.repositories.credential_repository import (
    LAST_USED_MIN_INTERVAL,
    ProviderCredentialRepository,
)
from app.models.governance import OrganizationGovernancePolicy
from app.models.model_provider_settings import OrgModelProviderSettings
from app.models.provider_credential import PROVIDER_CREDENTIAL_PROVIDERS

logger = get_logger("ai.providers.credential_resolver")

NAMESPACE_PROVIDER_RESOLUTION = "provider_resolution"
ORG_MODEL_CREDENTIALS_FLAG = "org_model_credentials"
AUTH_FAILED_ERROR_CODE = "auth_failed"


class CredentialRef(BaseModel):
    id: UUID
    version: int
    status: str


class OrgProviderResolutionState(BaseModel):
    """What resolution needs about an organization; never any key material."""

    own_keys_only: bool = False
    disabled_models: list[str] = Field(default_factory=list)
    fallback_model: str | None = None
    provider_security: ProviderSecurityPolicy = Field(default_factory=ProviderSecurityPolicy)
    credentials: dict[str, CredentialRef] = Field(default_factory=dict)


_STATE_ADAPTER: TypeAdapter[OrgProviderResolutionState] = TypeAdapter(OrgProviderResolutionState)


@dataclass(frozen=True)
class ResolvedCredential:
    """The key a call uses. ``secret`` is only set by ``load_secret`` and never printed."""

    provider: str
    source: CredentialSource
    credential_id: UUID | None = None
    version: int | None = None
    secret: SecretStr | None = field(default=None, repr=False, compare=False)
    # R11-09: the key's allowlisted base URL (None: the provider's default host).
    base_url: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class ResolvedRoute:
    """``state`` is None when organization keys are off for the organization (flag)."""

    credential: ResolvedCredential
    state: OrgProviderResolutionState | None


def select_credential(state: OrgProviderResolutionState, provider: str) -> ResolvedCredential:
    """Apply governance and the resolution order to a loaded state (no I/O)."""
    # Imported here: the profile service imports the providers package (import cycle).
    from app.domains.ai.profile.service import check_provider_key_governance

    check_provider_key_governance(provider, state.provider_security)
    ref = state.credentials.get(provider)
    if ref is not None and ref.status == "active":
        return ResolvedCredential(
            provider=provider,
            source=CredentialSource.organization,
            credential_id=ref.id,
            version=ref.version,
        )
    if ref is not None:
        raise ProviderNotConfiguredError("credential_invalid")
    if provider not in PROVIDER_CREDENTIAL_PROVIDERS:
        return ResolvedCredential(provider=provider, source=CredentialSource.platform)
    if settings.platform_key_fallback_enabled and not state.own_keys_only:
        return ResolvedCredential(provider=provider, source=CredentialSource.platform)
    raise ProviderNotConfiguredError("no_credential")


def _base_url_allowed(url: str) -> bool:
    from app.domains.model_provider.services.base_url_policy import base_url_allowed

    return base_url_allowed(url)


def _default_session_factory() -> async_sessionmaker[AsyncSession]:
    from app.db.session import SessionLocal

    return SessionLocal


class CredentialResolver:
    def __init__(
        self,
        *,
        repository: ProviderCredentialRepository | None = None,
        session_factory: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._repository = repository or ProviderCredentialRepository()
        self.session_factory = session_factory
        self._clock = clock
        self._last_touched: dict[UUID, float] = {}

    @asynccontextmanager
    async def _org_session(self, organization_id: UUID) -> AsyncIterator[AsyncSession]:
        """A short session bound to the organization (row-level security applies)."""
        factory = self.session_factory or _default_session_factory()
        with tenant_context_scope(organization_id):
            async with factory() as session:
                session.info["organization_id"] = organization_id
                yield session

    async def _load_state(
        self, session: AsyncSession, organization_id: UUID
    ) -> OrgProviderResolutionState:
        provider_settings = (
            await session.execute(
                select(
                    OrgModelProviderSettings.own_keys_only,
                    OrgModelProviderSettings.disabled_models,
                    OrgModelProviderSettings.fallback_model,
                ).where(OrgModelProviderSettings.organization_id == organization_id)
            )
        ).one_or_none()
        governance = (
            await session.execute(
                select(
                    OrganizationGovernancePolicy.local_only_mode,
                    OrganizationGovernancePolicy.cloud_fallback_allowed,
                    OrganizationGovernancePolicy.allowed_provider_profiles_json,
                ).where(OrganizationGovernancePolicy.organization_id == organization_id)
            )
        ).one_or_none()
        rows = await self._repository.list_for_org(session, organization_id=organization_id)
        state = OrgProviderResolutionState(
            credentials={
                row.provider: CredentialRef(id=row.id, version=row.version, status=row.status)
                for row in rows
            }
        )
        if provider_settings is not None:
            state.own_keys_only = bool(provider_settings[0])
            state.disabled_models = [str(m) for m in (provider_settings[1] or []) if m]
            state.fallback_model = provider_settings[2] or None
        if governance is not None:
            state.provider_security = ProviderSecurityPolicy(
                local_only_mode=bool(governance[0]),
                cloud_fallback_allowed=bool(governance[1]),
                allowed_provider_profiles=list(governance[2] or []),
            )
        return state

    async def _flag_enabled(self, session: AsyncSession, organization_id: UUID) -> bool:
        from app.domains.admin.services.feature_flag_service import FeatureFlagService

        return await FeatureFlagService().is_enabled(
            session, organization_id=organization_id, flag_name=ORG_MODEL_CREDENTIALS_FLAG
        )

    async def resolve(self, ctx: ProviderContext, provider: str) -> ResolvedRoute:
        """The key ``provider`` uses for ``ctx``'s organization (without the secret)."""
        organization_id = ctx.organization_id
        async with self._org_session(organization_id) as session:
            if not await self._flag_enabled(session, organization_id):
                return ResolvedRoute(
                    credential=ResolvedCredential(
                        provider=provider, source=CredentialSource.platform
                    ),
                    state=None,
                )

            async def load() -> OrgProviderResolutionState:
                return await self._load_state(session, organization_id)

            state = await get_or_load(
                scope=OrgScope(organization_id),
                namespace=NAMESPACE_PROVIDER_RESOLUTION,
                key_id="state",
                ttl=settings.cache_ttl_policies_seconds,
                adapter=_STATE_ADAPTER,
                loader=load,
            )
        try:
            credential = select_credential(state, provider)
        except ProviderNotConfiguredError as exc:
            logger.info(
                "provider.credential.not_configured",
                organization_id=str(organization_id),
                provider=provider,
                reason=exc.reason,
                task_type=ctx.task_type,
                request_id=ctx.request_id,
            )
            raise
        return ResolvedRoute(credential=credential, state=state)

    async def load_secret(
        self, ctx: ProviderContext, credential: ResolvedCredential
    ) -> ResolvedCredential:
        """``credential`` with its decrypted key, read from the organization's active row.

        The row may have been rotated since the state was cached: the returned version is
        the row's. A missing row or an undecryptable key raises ``ProviderNotConfiguredError``.
        """
        from app.shared.crypto.credential_cipher import (
            CredentialCipher,
            CredentialEncryptionError,
        )

        async with self._org_session(ctx.organization_id) as session:
            row = await self._repository.get_active(
                session, organization_id=ctx.organization_id, provider=credential.provider
            )
            if row is None:
                raise ProviderNotConfiguredError("credential_invalid")
            if row.base_url is not None and not _base_url_allowed(row.base_url):
                # The host left MODEL_PROVIDER_ALLOWED_HOSTS: never send the key there.
                logger.warning(
                    "provider.credential.base_url_not_allowed",
                    organization_id=str(ctx.organization_id),
                    provider=credential.provider,
                    credential_id=str(row.id),
                )
                raise ProviderNotConfiguredError("base_url_not_allowed")
            try:
                cipher = CredentialCipher.for_model_credentials()
                secret = cipher.decrypt(row.encrypted_secret, key_id=row.encryption_key_id)
            except CredentialEncryptionError as exc:
                logger.warning(
                    "provider.credential.decrypt_failed",
                    organization_id=str(ctx.organization_id),
                    provider=credential.provider,
                    credential_id=str(row.id),
                    error_type=type(exc).__name__,
                )
                raise ProviderNotConfiguredError("credential_unavailable") from None
            return ResolvedCredential(
                provider=credential.provider,
                source=CredentialSource.organization,
                credential_id=row.id,
                version=row.version,
                secret=SecretStr(secret),
                base_url=row.base_url,
            )

    def _prune_last_touched(self, now: float) -> None:
        """Forget throttle entries older than the interval, so the map holds only the keys
        used within the last interval (rotated and revoked keys age out)."""
        horizon = LAST_USED_MIN_INTERVAL.total_seconds()
        stale = [key for key, at in self._last_touched.items() if now - at >= horizon]
        for key in stale:
            del self._last_touched[key]

    async def touch_last_used(self, ctx: ProviderContext, credential: ResolvedCredential) -> None:
        """Record use of an organization key at most once per hour per process; never raises."""
        credential_id = credential.credential_id
        if credential.source is not CredentialSource.organization or credential_id is None:
            return
        now = self._clock()
        last = self._last_touched.get(credential_id)
        if last is not None and now - last < LAST_USED_MIN_INTERVAL.total_seconds():
            return
        self._prune_last_touched(now)
        self._last_touched[credential_id] = now
        try:
            async with self._org_session(ctx.organization_id) as session:
                await self._repository.touch_last_used(
                    session, organization_id=ctx.organization_id, credential_id=credential_id
                )
                await session.commit()
        except Exception as exc:
            logger.warning(
                "provider.credential.touch_failed",
                organization_id=str(ctx.organization_id),
                error_type=type(exc).__name__,
            )

    async def mark_invalid(self, ctx: ProviderContext, credential: ResolvedCredential) -> bool:
        """Mark the credential ``invalid`` after the provider rejected it, record the event,
        and alert the owners. Only the version that failed is marked (a key rotated in the
        meantime stays active); True when this call marked it."""
        async with self._org_session(ctx.organization_id) as session:
            row = await self._repository.get_live(
                session, organization_id=ctx.organization_id, provider=credential.provider
            )
            if (
                row is None
                or row.id != credential.credential_id
                or row.version != credential.version
                or row.status != "active"
            ):
                return False
            await self._repository.mark_invalid(session, row, error_code=AUTH_FAILED_ERROR_CODE)
            await self._repository.add_event(
                session,
                row=row,
                event_type="marked_invalid",
                actor_user_id=None,
                error_code=AUTH_FAILED_ERROR_CODE,
            )
            # R11-09: the audit trail records the runtime rejection like owner actions.
            from app.domains.admin import audit_events
            from app.domains.admin.services.audit_service import AuditLogService

            await AuditLogService().record(
                session,
                organization_id=ctx.organization_id,
                user_id=None,
                action=audit_events.MODEL_CREDENTIAL_MARKED_INVALID,
                resource_type="model_credential",
                resource_id=row.id,
                request_id=ctx.request_id,
                metadata={
                    "provider": row.provider,
                    "version": row.version,
                    "fingerprint_prefix": row.secret_fingerprint[:8],
                    "reason": AUTH_FAILED_ERROR_CODE,
                },
            )
            recipients = await owner_recipients(session, ctx.organization_id)
            await session.commit()
        logger.warning(
            "provider.credential.marked_invalid",
            organization_id=str(ctx.organization_id),
            provider=credential.provider,
            credential_id=str(credential.credential_id),
            version=credential.version,
        )
        send_key_rejected_alerts(ctx.organization_id, credential.provider, recipients)
        return True


default_credential_resolver = CredentialResolver()
