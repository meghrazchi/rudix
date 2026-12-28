from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ConnectorOAuthClientSettings, settings
from app.core.logging import get_logger
from app.db.tenant_context import bind_resolved_tenant
from app.domains.admin.services.audit_service import AuditLogService, sanitize_metadata
from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.repositories.account_links import AccountLinkRepository
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.repositories.item_access import ItemAccessRepository
from app.domains.connectors.schemas.credentials import OAuthCredentialPayload, OAuthTokenResponse
from app.domains.connectors.schemas.sign_in import KEY_AUTH_TYPES
from app.domains.connectors.services.account_link_rules import SIGNED_IN_BY, tenant_of
from app.domains.connectors.services.connector_service import (
    ConnectorBoundaryError,
    ConnectorPlatformService,
)
from app.domains.connectors.services.credential_vault import (
    ConnectorCredentialError,
    ConnectorCredentialVault,
)
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.domains.connectors.services.provider_registry import (
    ProviderRegistry,
    ProviderRegistryError,
    default_provider_registry,
)
from app.domains.connectors.services.setup_schema import MUST_CHOOSE
from app.domains.connectors.services.sync.common import FULL_PASS_NOW
from app.models.connector import ConnectorConnection, ConnectorProvider
from app.models.connector_credential import ConnectorCredential, ConnectorOAuthState
from app.models.connector_sync import ConnectorSyncJob
from app.models.enums import (
    ConnectorConnectionStatus,
    ConnectorCredentialStatus,
)

_logger = get_logger("connectors.oauth_lifecycle")

_ATLASSIAN_PROVIDER_KEYS: frozenset[str] = frozenset({"confluence", "jira"})
# Encrypted proof key in the stored sign-in state; never copied to the credential.
_PKCE_KEY = "pkce_verifier_encrypted"
_TOKEN_RESPONSE_IGNORED_SCOPES: frozenset[str] = frozenset(
    {"offline_access", "openid", "profile", "email"}
)


# The connection row is locked while the token is exchanged.
_REFRESH_DEADLINE_SECONDS = 60


class OAuthLifecycleError(ValueError):
    """Base safe error for connector OAuth lifecycle failures."""


class OAuthStateValidationError(OAuthLifecycleError):
    """Raised when OAuth callback state is missing, expired, reused, or invalid."""


class OAuthRefreshError(OAuthLifecycleError):
    """Raised when OAuth refresh fails and the connector must stop syncing."""


class OAuthUnavailableError(OAuthLifecycleError):
    """The token endpoint did not answer: nothing is known about the sign-in."""


class OAuthRefreshUnavailableError(OAuthRefreshError):
    """The token could not be refreshed now; the credential stays as it is."""


class ConnectorSyncBlockedError(OAuthLifecycleError):
    """Raised when a disabled or revoked connection is requested for sync."""


class OAuthTokenClient(Protocol):
    async def exchange_code(
        self,
        *,
        provider_key: str,
        code: str,
        redirect_uri: str,
        scopes: list[str],
    ) -> OAuthTokenResponse: ...

    async def refresh(
        self,
        *,
        provider_key: str,
        refresh_token: str,
        scopes: list[str],
    ) -> OAuthTokenResponse: ...

    async def revoke(
        self,
        *,
        provider_key: str,
        token: str,
        token_type_hint: str,
    ) -> None: ...


@dataclass(frozen=True)
class OAuthConnectResult:
    state: str
    authorization_url: str
    expires_at: datetime
    scopes: list[str]


class ConnectorOAuthLifecycleService:
    def __init__(
        self,
        *,
        repository: ConnectorRepository | None = None,
        platform_service: ConnectorPlatformService | None = None,
        provider_registry: ProviderRegistry | None = None,
        vault: ConnectorCredentialVault | None = None,
        token_client: OAuthTokenClient | None = None,
        audit_service: AuditLogService | None = None,
        oauth_client_settings: list[ConnectorOAuthClientSettings] | None = None,
        state_ttl_seconds: int = 600,
        refresh_skew_seconds: int = 60,
    ) -> None:
        self.repository = repository or ConnectorRepository()
        self.links = AccountLinkRepository()
        self.item_access = ItemAccessRepository()
        self.provider_registry = provider_registry or default_provider_registry
        self.platform_service = platform_service or ConnectorPlatformService(
            repository=self.repository,
            provider_registry=self.provider_registry,
        )
        self.vault = vault or ConnectorCredentialVault(repository=self.repository)
        self.token_client = token_client
        self.audit_service = audit_service or AuditLogService()
        self.oauth_client_settings = (
            oauth_client_settings
            if oauth_client_settings is not None
            else list(settings.connector_oauth_clients)
        )
        self.state_ttl_seconds = state_ttl_seconds
        self.refresh_skew_seconds = refresh_skew_seconds

    async def begin_connect(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        provider_key: str,
        redirect_uri: str,
        user_id: UUID | None = None,
        requested_scopes: list[str] | None = None,
        collection_id: UUID | None = None,
        connection_id: UUID | None = None,
        display_name: str | None = None,
        external_account_id: str | None = None,
        client_id: str | None = None,
        config: dict | None = None,
        now: datetime | None = None,
    ) -> OAuthConnectResult:
        provider = self.provider_registry.require(provider_key)
        if provider.oauth is None:
            raise OAuthLifecycleError("connector provider does not support OAuth")
        try:
            scopes = self.provider_registry.validate_scopes(provider_key, requested_scopes)
        except ProviderRegistryError as exc:
            raise OAuthLifecycleError(str(exc)) from exc
        client_config = self._require_oauth_client(provider_key)
        try:
            authorization_endpoint = provider.oauth.resolve_endpoint(
                provider.oauth.authorization_endpoint, config
            )
        except ValueError as exc:
            raise OAuthLifecycleError(str(exc)) from exc
        effective_redirect_uri = (
            str(client_config.redirect_uri) if client_config.redirect_uri else redirect_uri
        )
        if collection_id is not None:
            await self.platform_service.require_collection(session, organization_id, collection_id)
        if connection_id is not None:
            await self.platform_service.require_connection(session, organization_id, connection_id)

        state = secrets.token_urlsafe(32)
        extra_params = dict(provider.oauth.additional_authorization_params)
        proof: dict[str, str] = {}
        if provider.oauth.use_pkce:
            verifier = secrets.token_urlsafe(64)
            extra_params |= {
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
            }
            proof[_PKCE_KEY] = self.vault.cipher.encrypt(verifier).ciphertext
        current_time = now or datetime.now(tz=UTC)
        expires_at = current_time + timedelta(seconds=self.state_ttl_seconds)
        await self.repository.create_oauth_state(
            session,
            organization_id=organization_id,
            provider_key=provider.key,
            state_hash=_hash_state(state),
            redirect_uri=effective_redirect_uri,
            requested_scopes=scopes,
            expires_at=expires_at,
            created_by_user_id=user_id,
            connection_id=connection_id,
            collection_id=collection_id,
            display_name=display_name,
            external_account_id=external_account_id,
            config={
                "client_id_set": bool(client_config.client_id),
                "redirect_uri": effective_redirect_uri,
                **(config or {}),
                **proof,
            },
        )
        await self._audit(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action=ConnectorAuditAction.oauth_connect_started.value,
            resource_id=connection_id,
            metadata={
                "provider_key": provider.key,
                "scopes": scopes,
                "collection_id": str(collection_id) if collection_id else None,
                "display_name": display_name,
            },
        )
        return OAuthConnectResult(
            state=state,
            authorization_url=_authorization_url(
                authorization_endpoint=authorization_endpoint,
                state=state,
                redirect_uri=effective_redirect_uri,
                scopes=scopes,
                client_id=client_config.client_id,
                additional_params=extra_params,
                scope_separator=provider.oauth.scope_separator,
            ),
            expires_at=expires_at,
            scopes=scopes,
        )

    async def complete_callback(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        state: str,
        code: str | None = None,
        error: str | None = None,
        user_id: UUID | None = None,
        now: datetime | None = None,
    ) -> ConnectorConnection:
        current_time = now or datetime.now(tz=UTC)
        oauth_state = await self._require_valid_state(
            session,
            organization_id=organization_id,
            state=state,
            now=current_time,
        )
        return await self._complete_callback_for_state(
            session,
            oauth_state=oauth_state,
            organization_id=organization_id,
            state=state,
            code=code,
            error=error,
            user_id=user_id,
            now=current_time,
        )

    async def complete_callback_public(
        self,
        session: AsyncSession,
        *,
        state: str,
        code: str | None = None,
        error: str | None = None,
        now: datetime | None = None,
    ) -> ConnectorConnection:
        current_time = now or datetime.now(tz=UTC)
        oauth_state = await self._require_valid_state_by_hash(
            session,
            state=state,
            now=current_time,
        )
        # C1 (R10-04): the browser callback has no principal; bind the state's organisation
        # before the connection and credential writes (strict tables).
        await bind_resolved_tenant(
            session, oauth_state.organization_id, path="connector_oauth_callback"
        )
        return await self._complete_callback_for_state(
            session,
            oauth_state=oauth_state,
            organization_id=oauth_state.organization_id,
            state=state,
            code=code,
            error=error,
            user_id=oauth_state.created_by_user_id,
            now=current_time,
        )

    async def get_valid_oauth_payload(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        now: datetime | None = None,
    ) -> OAuthCredentialPayload:
        current_time = now or datetime.now(tz=UTC)
        connection = await self.platform_service.require_connection(
            session, organization_id, connection_id
        )
        if connection.status != ConnectorConnectionStatus.active.value:
            raise ConnectorSyncBlockedError("connector connection is not active")

        credential, payload = await self.vault.load_current(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
        )
        if not isinstance(payload, OAuthCredentialPayload):
            raise ConnectorCredentialError("connector credential is not OAuth")
        if _is_expired(
            credential.expires_at or payload.expires_at, current_time, self.refresh_skew_seconds
        ):
            return await self.refresh_oauth_credential(
                session,
                organization_id=organization_id,
                connection_id=connection_id,
                now=current_time,
            )

        await self.vault.mark_used(session, credential=credential, used_at=current_time)
        return payload

    async def refresh_oauth_credential(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        now: datetime | None = None,
        used_access_token: str | None = None,
    ) -> OAuthCredentialPayload:
        """Exchange the refresh token for a new one, one worker at a time.

        Many providers accept a refresh token once, so a second use would end the connection.
        ``used_access_token`` is the token the caller has: when the stored one is already
        another, somebody else refreshed it while this caller waited, and that one is returned.
        """
        current_time = now or datetime.now(tz=UTC)
        if self.token_client is None:
            raise OAuthRefreshError("OAuth token client is not configured")
        connection = await self.platform_service.require_connection(
            session, organization_id, connection_id
        )
        await self.repository.lock_connection(session, connection_id=connection.id)
        credential, payload = await self.vault.load_current(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
        )
        if credential.auth_type in KEY_AUTH_TYPES:
            # Nothing is wrong with the key: it must not be marked as broken.
            raise OAuthRefreshError("this connection uses a key; enter the key again instead")
        if not isinstance(payload, OAuthCredentialPayload) or payload.refresh_token is None:
            await self._mark_refresh_failed(
                session,
                connection=connection,
                credential=credential,
                reason="missing_refresh_token",
            )
            raise OAuthRefreshError("connector credential cannot be refreshed")
        if used_access_token is not None and payload.access_token != used_access_token:
            return payload

        try:
            refresh_key = await self._provider_key(session, connection)
            token_response = await with_deadline(
                self.token_client.refresh(
                    provider_key=refresh_key,
                    refresh_token=payload.refresh_token,
                    scopes=list(credential.scopes_json or payload.scopes),
                    **self._endpoint_config(refresh_key, credential.metadata_json),
                ),
                _REFRESH_DEADLINE_SECONDS,
            )
        except (OAuthUnavailableError, ConnectorProviderUnavailableError) as exc:
            # The connection must not stop working because of a short outage.
            raise OAuthRefreshUnavailableError("the sign-in service did not answer") from exc
        except Exception as exc:
            await self._mark_refresh_failed(
                session,
                connection=connection,
                credential=credential,
                reason=exc.__class__.__name__,
            )
            await self._audit(
                session,
                organization_id=organization_id,
                user_id=None,
                action="connector.oauth.refresh_failed",
                resource_id=connection.id,
                metadata={
                    "provider_key": await self._provider_key(session, connection),
                    "reason": exc.__class__.__name__,
                },
            )
            raise OAuthRefreshError("connector credential refresh failed") from exc

        provider_key = await self._provider_key(session, connection)
        try:
            scopes = _resolve_effective_oauth_scopes(
                self.provider_registry,
                provider_key,
                token_response.resolved_scopes(list(credential.scopes_json or payload.scopes)),
                fallback_scopes=list(credential.scopes_json or payload.scopes),
                operator_scopes=self._operator_scopes(provider_key),
            )
        except ProviderRegistryError as exc:
            await self._mark_refresh_failed(
                session,
                connection=connection,
                credential=credential,
                reason=exc.__class__.__name__,
            )
            await self._audit(
                session,
                organization_id=organization_id,
                user_id=None,
                action="connector.oauth.refresh_failed",
                resource_id=connection.id,
                metadata={
                    "provider_key": provider_key,
                    "reason": exc.__class__.__name__,
                },
            )
            raise OAuthRefreshError("connector credential refresh failed") from exc
        refreshed_payload = OAuthCredentialPayload(
            access_token=token_response.access_token,
            refresh_token=token_response.refresh_token or payload.refresh_token,
            token_type=token_response.token_type,
            expires_at=_resolve_expires_at(token_response, current_time),
            scopes=scopes,
            provider_account_id=token_response.provider_account_id or payload.provider_account_id,
        )
        await self.vault.store(
            session,
            connection=connection,
            payload=refreshed_payload,
            scopes=scopes,
            metadata={
                # The chosen sources and the site the token belongs to; without them the
                # next sync would read everything the token can reach.
                **(credential.metadata_json or {}),
                **token_response.metadata,
                "provider_key": provider_key,
                "oauth_flow": "refresh",
                "has_refresh_token": refreshed_payload.refresh_token is not None,
            },
            issued_at=current_time,
            expires_at=refreshed_payload.expires_at,
            refreshed=True,
        )
        await self._audit(
            session,
            organization_id=organization_id,
            user_id=None,
            action="connector.oauth.token_refreshed",
            resource_id=connection.id,
            metadata={
                "provider_key": provider_key,
                "scopes": scopes,
                "expires_at": refreshed_payload.expires_at.isoformat()
                if refreshed_payload.expires_at
                else None,
            },
        )
        return refreshed_payload

    async def disconnect(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        user_id: UUID | None = None,
        now: datetime | None = None,
    ) -> dict:
        current_time = now or datetime.now(tz=UTC)
        connection = await self.platform_service.require_connection(
            session, organization_id, connection_id
        )
        revoked_tokens, revoke_failed = 0, False
        credential: ConnectorCredential | None = await self.repository.get_current_credential(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
        )
        if credential is not None:
            try:
                _, payload = await self.vault.load_current(
                    session,
                    organization_id=organization_id,
                    connection_id=connection_id,
                )
            except ConnectorCredentialError:
                payload = None
            if (
                self.token_client is not None
                and isinstance(payload, OAuthCredentialPayload)
                and payload.access_token
            ):
                revoked_tokens, revoke_failed = await self.revoke_tokens(
                    provider_key=await self._provider_key(session, connection),
                    payload=payload,
                    config=credential.metadata_json,
                )
            await self.repository.mark_credential_status(
                session,
                credential=credential,
                status=ConnectorCredentialStatus.revoked.value,
                revoked_at=current_time,
            )
            credential.status = ConnectorCredentialStatus.revoked.value
            credential.revoked_at = current_time
            await self.repository.update_connection_auth_metadata(
                session,
                connection=connection,
                auth_config=self.vault.safe_connection_auth_config(connection, credential),
                status=ConnectorConnectionStatus.revoked,
                error_message=None,
            )
        else:
            await self.repository.update_connection_auth_metadata(
                session,
                connection=connection,
                auth_config=sanitize_metadata(connection.auth_config_json),
                status=ConnectorConnectionStatus.revoked,
                error_message=None,
            )

        # Without the source nobody keeps access through an account there.
        await self.links.remove_all(
            session, organization_id=organization_id, connection_id=connection_id
        )
        disabled_jobs = await self.repository.disable_sync_jobs_for_connection(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
        )
        await self._audit(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action="connector.connection.revoked",
            resource_id=connection.id,
            metadata={
                "provider_key": await self._provider_key(session, connection),
                "disabled_sync_jobs": disabled_jobs,
                "remote_revoked_token_count": revoked_tokens,
                "remote_revoke_failed": revoke_failed,
            },
        )
        await self._audit(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action=ConnectorAuditAction.connection_disconnected.value,
            resource_id=connection.id,
            metadata={
                "provider_key": await self._provider_key(session, connection),
                "status": ConnectorConnectionStatus.revoked.value,
            },
        )
        return {
            "connection_id": str(connection.id),
            "status": ConnectorConnectionStatus.revoked.value,
            "disabled_sync_jobs": disabled_jobs,
            "remote_revoked_token_count": revoked_tokens,
            "remote_revoke_failed": revoke_failed,
        }

    async def delete_connection(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        user_id: UUID | None = None,
        now: datetime | None = None,
    ) -> None:
        """Disconnect (revoke tokens) then hard-delete the connection record."""
        await self.disconnect(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
            user_id=user_id,
            now=now,
        )
        connection = await self.platform_service.require_connection(
            session, organization_id, connection_id
        )
        await self.repository.delete_connection(session, connection_id=connection_id)
        await self._audit(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action=ConnectorAuditAction.connection_deleted.value,
            resource_id=connection_id,
            metadata={
                "provider_key": await self._provider_key(session, connection),
                "status": ConnectorConnectionStatus.revoked.value,
            },
        )

    async def diagnostics(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
    ) -> dict:
        connection = await self.platform_service.require_connection(
            session, organization_id, connection_id
        )
        credential = await self.repository.get_current_credential(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
        )
        auth_config = sanitize_metadata(connection.auth_config_json)
        return {
            "connection_id": str(connection.id),
            "provider_key": await self._provider_key(session, connection),
            "status": connection.status,
            "error_message": connection.error_message,
            "auth_type": credential.auth_type if credential is not None else None,
            "credential_status": credential.status if credential is not None else None,
            "credential_version": credential.version if credential is not None else None,
            "credential_fingerprint": credential.secret_fingerprint
            if credential is not None
            else None,
            "scopes": list(credential.scopes_json or []) if credential is not None else [],
            "expires_at": credential.expires_at.isoformat()
            if credential is not None and credential.expires_at is not None
            else None,
            "metadata": auth_config,
        }

    async def _require_valid_state(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        state: str,
        now: datetime,
    ) -> ConnectorOAuthState:
        state_hash = _hash_state(state)
        oauth_state = await self.repository.get_oauth_state_by_hash(
            session,
            organization_id=organization_id,
            state_hash=state_hash,
        )
        if oauth_state is None:
            raise OAuthStateValidationError("OAuth state is invalid")
        if oauth_state.consumed_at is not None:
            raise OAuthStateValidationError("OAuth state has already been used")
        if _as_aware(oauth_state.expires_at) <= now:
            await self.repository.consume_oauth_state(
                session,
                state=oauth_state,
                consumed_at=now,
                failure_reason="expired",
            )
            raise OAuthStateValidationError("OAuth state has expired")
        return oauth_state

    async def _require_valid_state_by_hash(
        self,
        session: AsyncSession,
        *,
        state: str,
        now: datetime,
    ) -> ConnectorOAuthState:
        state_hash = _hash_state(state)
        oauth_state = await self.repository.get_oauth_state_by_hash_any(
            session,
            state_hash=state_hash,
        )
        if oauth_state is None:
            raise OAuthStateValidationError("OAuth state is invalid")
        if oauth_state.consumed_at is not None:
            raise OAuthStateValidationError("OAuth state has already been used")
        if _as_aware(oauth_state.expires_at) <= now:
            await self.repository.consume_oauth_state(
                session,
                state=oauth_state,
                consumed_at=now,
                failure_reason="expired",
            )
            raise OAuthStateValidationError("OAuth state has expired")
        return oauth_state

    async def _complete_callback_for_state(
        self,
        session: AsyncSession,
        *,
        oauth_state: ConnectorOAuthState,
        organization_id: UUID,
        state: str,
        code: str | None,
        error: str | None,
        user_id: UUID | None,
        now: datetime,
    ) -> ConnectorConnection:
        state_config = dict(oauth_state.config_json or {})
        encrypted_proof = state_config.pop(_PKCE_KEY, None)
        if error is not None:
            await self.repository.consume_oauth_state(
                session,
                state=oauth_state,
                consumed_at=now,
                failure_reason="provider_error",
            )
            await self._audit(
                session,
                organization_id=organization_id,
                user_id=user_id,
                action="connector.oauth.callback_failed",
                resource_id=oauth_state.connection_id,
                metadata={
                    "provider_key": oauth_state.provider_key,
                    "reason": "provider_error",
                    "error": error,
                },
            )
            raise OAuthStateValidationError("OAuth provider returned an error")

        if code is None or not code.strip():
            raise OAuthStateValidationError("OAuth callback code is required")
        if self.token_client is None:
            raise OAuthLifecycleError("OAuth token client is not configured")

        token_response = await self.token_client.exchange_code(
            provider_key=oauth_state.provider_key,
            code=code.strip(),
            redirect_uri=oauth_state.redirect_uri,
            scopes=list(oauth_state.requested_scopes_json or []),
            **self._endpoint_config(oauth_state.provider_key, state_config),
            **self._exchange_proof(oauth_state.provider_key, state, encrypted_proof),
        )
        try:
            scopes = _resolve_effective_oauth_scopes(
                self.provider_registry,
                oauth_state.provider_key,
                token_response.resolved_scopes(list(oauth_state.requested_scopes_json or [])),
                fallback_scopes=list(oauth_state.requested_scopes_json or []),
                operator_scopes=self._operator_scopes(oauth_state.provider_key),
            )
        except ProviderRegistryError as exc:
            raise OAuthLifecycleError(str(exc)) from exc
        expires_at = _resolve_expires_at(token_response, now)
        payload = OAuthCredentialPayload(
            access_token=token_response.access_token,
            refresh_token=token_response.refresh_token,
            token_type=token_response.token_type,
            expires_at=expires_at,
            scopes=scopes,
            provider_account_id=token_response.provider_account_id,
        )

        # For providers that expose an accessible-resources endpoint (e.g. Atlassian),
        # discover the cloud_id and site_url now so the adapter can use the correct
        # api.atlassian.com/ex/confluence/{cloud_id}/... URL format.
        resource_metadata = await self._fetch_accessible_resources_metadata(
            provider_key=oauth_state.provider_key,
            access_token=token_response.access_token,
        )

        account_metadata = await self._fetch_connected_account(
            provider_key=oauth_state.provider_key, access_token=token_response.access_token
        )

        connection = await self._connection_for_state(
            session,
            organization_id=organization_id,
            oauth_state=oauth_state,
            external_account_id=token_response.provider_account_id,
        )
        previous = await self.repository.get_current_credential(
            session, organization_id=organization_id, connection_id=connection.id
        )
        before = dict(previous.metadata_json or {}) if previous is not None else None
        await self.vault.store(
            session,
            connection=connection,
            payload=payload,
            scopes=scopes,
            metadata={
                # Signing in again keeps the chosen sources unless the request changes them.
                **(self._first_marks(oauth_state.provider_key) if before is None else before),
                "provider_key": oauth_state.provider_key,
                "oauth_flow": "callback",
                "has_refresh_token": token_response.refresh_token is not None,
                **state_config,
                **token_response.metadata,
                **resource_metadata,
                **account_metadata,
                SIGNED_IN_BY: str(oauth_state.created_by_user_id or ""),
            },
            issued_at=now,
            expires_at=expires_at,
        )
        await self._close_for_other_tenant(
            session, connection=connection, provider_key=oauth_state.provider_key, before=before
        )
        await self.repository.consume_oauth_state(
            session,
            state=oauth_state,
            consumed_at=now,
        )
        await self._audit(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action="connector.oauth.connected"
            if oauth_state.connection_id is None
            else "connector.oauth.reconnected",
            resource_id=connection.id,
            metadata={
                "provider_key": oauth_state.provider_key,
                "scopes": scopes,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        return connection

    def _first_marks(self, provider_key: str) -> dict[str, Any]:
        """A new connection has to choose, also where older ones go on without a choice."""
        is_optional = self.provider_registry.require(provider_key).source_optional
        return {MUST_CHOOSE: True} if is_optional else {}

    async def _close_for_other_tenant(
        self,
        session: AsyncSession,
        *,
        connection: ConnectorConnection,
        provider_key: str,
        before: dict[str, Any] | None,
    ) -> None:
        """Account ids of one workspace can mean somebody else in another one, so links and
        stored readers end. Items stay closed until a full pass has read their access."""
        credential = await self.repository.get_current_credential(
            session, organization_id=connection.organization_id, connection_id=connection.id
        )
        registration = self.provider_registry.require(provider_key)
        after = credential.metadata_json if credential is not None else None
        if before is None or tenant_of(registration, before) == tenant_of(registration, after):
            return
        mine = {"organization_id": connection.organization_id, "connection_id": connection.id}
        removed = await self.links.remove_all(session, **mine)
        await self.item_access.close_connection(session, **mine)
        await session.execute(
            update(ConnectorSyncJob).filter_by(**mine).values(last_full_run_at=FULL_PASS_NOW)
        )
        await self._audit(
            session,
            organization_id=connection.organization_id,
            user_id=None,
            action=ConnectorAuditAction.account_links_removed.value,
            resource_id=connection.id,
            metadata={"provider_key": provider_key, "links": removed},
        )

    async def _connection_for_state(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        oauth_state: ConnectorOAuthState,
        external_account_id: str | None,
    ) -> ConnectorConnection:
        if oauth_state.connection_id is not None:
            return await self.platform_service.require_connection(
                session, organization_id, oauth_state.connection_id
            )
        try:
            return await self.platform_service.create_connection(
                session,
                organization_id=organization_id,
                provider_key=oauth_state.provider_key,
                display_name=oauth_state.display_name or oauth_state.provider_key,
                collection_id=oauth_state.collection_id,
                created_by_user_id=oauth_state.created_by_user_id,
                external_account_id=external_account_id or oauth_state.external_account_id,
                auth_config={
                    "provider_key": oauth_state.provider_key,
                    **(oauth_state.config_json or {}),
                },
            )
        except ConnectorBoundaryError:
            raise

    async def _fetch_accessible_resources_metadata(
        self,
        *,
        provider_key: str,
        access_token: str,
    ) -> dict[str, Any]:
        """Call the provider's accessible-resources endpoint (if any) and return
        metadata to merge into the credential: cloud_id, site_url, accessible_resources.

        Failure is non-fatal: logs a warning and returns an empty dict so the
        OAuth callback still succeeds. The adapter will raise ConnectorAuthError
        if cloud_id is missing when the sync eventually runs.
        """
        provider = self.provider_registry.get(provider_key)
        if provider is None or provider.oauth is None:
            return {}
        endpoint = provider.oauth.accessible_resources_endpoint
        if not endpoint:
            return {}
        if self.token_client is None or not hasattr(
            self.token_client, "fetch_accessible_resources"
        ):
            return {}
        try:
            resources: list[dict] = await self.token_client.fetch_accessible_resources(  # type: ignore[attr-defined]
                access_token=access_token,
                endpoint=endpoint,
            )
        except Exception as exc:
            _logger.warning(
                "connector.oauth.accessible_resources_failed",
                provider_key=provider_key,
                error=str(exc)[:200],
            )
            return {}
        if not resources:
            return {}
        primary = resources[0]
        return {
            "cloud_id": primary.get("id"),
            "site_url": (primary.get("url") or "").rstrip("/"),
            "accessible_resources": resources,
        }

    async def _fetch_connected_account(
        self, *, provider_key: str, access_token: str
    ) -> dict[str, str]:
        """Values of the account a sign-in is for. Empty ones when the provider does not say, so
        that nothing of an earlier sign-in stays."""
        oauth = self.provider_registry.require(provider_key).oauth
        request = oauth.connected_account if oauth is not None else None
        if request is None:
            return {}
        try:
            found = await with_deadline(
                self.token_client.fetch_connected_account(  # type: ignore[union-attr]
                    access_token=access_token, request=request
                ),
                _REFRESH_DEADLINE_SECONDS,
            )
        except Exception as exc:
            _logger.warning(
                "connector.oauth.connected_account_failed",
                provider_key=provider_key,
                error=type(exc).__name__,
            )
            found = {}
        return {name: found.get(name, "") for name in request.fields}

    async def _mark_refresh_failed(
        self,
        session: AsyncSession,
        *,
        connection: ConnectorConnection,
        credential: ConnectorCredential,
        reason: str,
    ) -> None:
        await self.repository.mark_credential_status(
            session,
            credential=credential,
            status=ConnectorCredentialStatus.error.value,
            error_message="refresh_failed",
        )
        await self.repository.update_connection_auth_metadata(
            session,
            connection=connection,
            auth_config=sanitize_metadata(
                {
                    **(connection.auth_config_json or {}),
                    "credential_status": ConnectorCredentialStatus.error.value,
                    "refresh_error": reason,
                }
            ),
            status=ConnectorConnectionStatus.error,
            error_message="Connector credential refresh failed",
        )

    async def revoke_tokens(
        self,
        *,
        provider_key: str,
        payload: OAuthCredentialPayload,
        config: dict | None = None,
    ) -> tuple[int, bool]:
        """How many tokens were given back, and whether one could not be.

        A provider that does not answer never keeps a connection open: Rudix forgets the
        tokens either way, and the caller tells the admin to remove the access there.
        """
        if self.token_client is None:
            return 0, False
        extra = self._endpoint_config(provider_key, config)
        tokens = [("refresh_token", payload.refresh_token), ("access_token", payload.access_token)]
        revoked_tokens, failed = 0, False
        for hint, token in tokens:
            if not token:
                continue
            try:
                await self.token_client.revoke(
                    provider_key=provider_key, token=token, token_type_hint=hint, **extra
                )
                revoked_tokens += 1
            except OAuthLifecycleError as exc:
                failed = True
                _logger.warning(
                    "connector.oauth.remote_revoke_failed",
                    provider_key=provider_key,
                    token_type=hint,
                    error=exc.__class__.__name__,
                )
        return revoked_tokens, failed

    def _exchange_proof(
        self, provider_key: str, state: str, encrypted_proof: str | None
    ) -> dict[str, Any]:
        """Extra arguments of the code exchange, only for providers that ask for them."""
        extra: dict[str, Any] = {}
        if encrypted_proof is not None:
            extra["code_verifier"] = self.vault.cipher.decrypt(encrypted_proof)
        provider = self.provider_registry.get(provider_key)
        if provider and provider.oauth and "state" in provider.oauth.exchange_sends:
            extra["state"] = state
        return extra

    def _endpoint_config(self, provider_key: str, config: dict | None) -> dict[str, Any]:
        """``config=`` for the token client, only for providers with a host per customer."""
        provider = self.provider_registry.get(provider_key)
        if provider is None or provider.oauth is None or not provider.oauth.endpoint_params:
            return {}
        return {"config": dict(config or {})}

    async def _provider_key(
        self,
        session: AsyncSession,
        connection: ConnectorConnection,
    ) -> str:
        auth_config_provider_key = (connection.auth_config_json or {}).get("provider_key")
        if isinstance(auth_config_provider_key, str) and auth_config_provider_key.strip():
            return auth_config_provider_key.strip().lower()
        result = await session.execute(
            select(ConnectorProvider.key).where(ConnectorProvider.id == connection.provider_id)
        )
        provider_key = result.scalar_one()
        return provider_key.strip().lower()

    async def _audit(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None,
        action: str,
        resource_id: UUID | None,
        metadata: dict,
    ) -> None:
        await self.audit_service.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action=action,
            resource_type="connector_connection",
            resource_id=resource_id,
            metadata=metadata,
        )

    def _operator_scopes(self, provider_key: str) -> list[str]:
        client = find_oauth_client(self.oauth_client_settings, provider_key)
        return list(client.token_scopes) if client is not None else []

    def _require_oauth_client(self, provider_key: str) -> ConnectorOAuthClientSettings:
        normalized_provider_key = provider_key.strip().lower()
        client_config = find_oauth_client(self.oauth_client_settings, normalized_provider_key)
        if client_config is not None:
            return client_config
        raise OAuthLifecycleError(
            f"connector OAuth client is not configured for provider {normalized_provider_key!r}. "
            f"Add an entry with provider_key={normalized_provider_key!r} "
            f"(or 'atlassian' to cover all Atlassian products) to CONNECTOR_OAUTH_CLIENTS."
        )


def find_oauth_client(
    clients: Iterable[ConnectorOAuthClientSettings], provider_key: str
) -> ConnectorOAuthClientSettings | None:
    """The app credentials of a provider; Atlassian products can share one ``atlassian`` entry."""
    by_key = {client.provider_key: client for client in clients}
    key = provider_key.strip().lower()
    if key not in by_key and key in _ATLASSIAN_PROVIDER_KEYS:
        return by_key.get("atlassian")
    return by_key.get(key)


def _hash_state(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _authorization_url(
    *,
    authorization_endpoint: str,
    state: str,
    redirect_uri: str,
    scopes: list[str],
    client_id: str | None,
    additional_params: dict[str, str],
    scope_separator: str = " ",
) -> str:
    query = {
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": scope_separator.join(scopes),
        "state": state,
        **additional_params,
    }
    if client_id is not None:
        query["client_id"] = client_id
    return f"{authorization_endpoint}?{urlencode(query)}"


def _resolve_expires_at(response: OAuthTokenResponse, now: datetime) -> datetime | None:
    if response.expires_at is not None:
        return _as_aware(response.expires_at)
    if response.expires_in is None:
        return None
    return now + timedelta(seconds=response.expires_in)


def _is_expired(
    expires_at: datetime | None,
    now: datetime,
    refresh_skew_seconds: int,
) -> bool:
    if expires_at is None:
        return False
    return _as_aware(expires_at) <= now + timedelta(seconds=refresh_skew_seconds)


def _resolve_effective_oauth_scopes(
    provider_registry: ProviderRegistry,
    provider_key: str,
    token_scopes: list[str] | tuple[str, ...] | None,
    *,
    fallback_scopes: list[str] | tuple[str, ...] | None,
    operator_scopes: Iterable[str] = (),
) -> list[str]:
    provider = provider_registry.require(provider_key)
    if provider.oauth is None:
        raise OAuthLifecycleError("connector provider does not support OAuth")

    token_effective_scopes = [
        scope
        for scope in _normalize_scopes(token_scopes or [])
        if scope not in _TOKEN_RESPONSE_IGNORED_SCOPES
    ]
    fallback_effective_scopes = [
        scope
        for scope in _normalize_scopes(fallback_scopes or [])
        if scope not in _TOKEN_RESPONSE_IGNORED_SCOPES
    ]
    effective_scopes = token_effective_scopes
    missing_required = set(provider.oauth.required_scopes).difference(effective_scopes)
    if missing_required and not set(provider.oauth.required_scopes).difference(
        fallback_effective_scopes
    ):
        effective_scopes = fallback_effective_scopes
        missing_required = set(provider.oauth.required_scopes).difference(effective_scopes)
    if missing_required:
        missing_text = ", ".join(sorted(missing_required))
        raise ProviderRegistryError(
            f"requested OAuth scopes are missing required scopes: {missing_text}"
        )

    allowed = set(provider.oauth.allowed_scopes)
    if provider.oauth.accepts_operator_scopes:
        allowed.update(operator_scopes)
    unsupported = set(effective_scopes).difference(allowed)
    if unsupported:
        unsupported_text = ", ".join(sorted(unsupported))
        raise ProviderRegistryError(
            f"requested OAuth scopes are not allowed for {provider.key}: {unsupported_text}"
        )
    return effective_scopes


def _as_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _normalize_scopes(scopes: list[str] | tuple[str, ...]) -> list[str]:
    normalized: list[str] = []
    for raw_scope in scopes:
        scope = raw_scope.strip()
        if scope and scope not in normalized:
            normalized.append(scope)
    return normalized
