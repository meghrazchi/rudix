"""Connect or reconnect a source with a key or token that an admin types in.

The key is tried at the provider once and then stored in the encrypted vault, nowhere else.
Messages, audit rows, and logs name fields by their title and never hold a value.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.schemas.credentials import (
    ApiTokenCredentialPayload,
    ServiceAccountCredentialPayload,
)
from app.domains.connectors.schemas.sign_in import API_TOKEN_FIELD, ProviderKeySignIn
from app.domains.connectors.services.connector_service import (
    ConnectorBoundaryError,
    ConnectorPlatformService,
)
from app.domains.connectors.services.credential_vault import ConnectorCredentialVault
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.provider_adapter import ConnectorRateLimitError
from app.domains.connectors.services.setup import ConnectorSetupService
from app.domains.connectors.services.setup_schema import SettingsError, checked_changes
from app.domains.connectors.services.sync.errors import describe
from app.domains.connectors.services.sync.planner import SyncPlanner
from app.models.connector import ConnectorConnection
from app.models.enums import ConnectorAuthType

_CODES = {
    "auth_error": "key_refused",
    "permission_denied": "key_not_allowed",
    "source_timeout": "source_unavailable",
    "source_unavailable": "source_unavailable",
}
_Payload = ApiTokenCredentialPayload | ServiceAccountCredentialPayload


class KeySignInError(ValueError):
    """The connection was not made or changed. The message is safe to show."""

    def __init__(self, code: str, message: str, *, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after_seconds = retry_after_seconds


class KeySignInService:
    def __init__(
        self,
        *,
        setup: ConnectorSetupService,
        planner: SyncPlanner,
        platform_service: ConnectorPlatformService | None = None,
        vault: ConnectorCredentialVault | None = None,
    ) -> None:
        self.setup = setup
        self.planner = planner
        self.platform_service = platform_service or ConnectorPlatformService()
        self.vault = vault or ConnectorCredentialVault()

    async def connect(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        provider_key: str,
        credentials: Mapping[str, SecretStr],
        config: dict[str, Any],
        display_name: str | None = None,
        collection_id: UUID | None = None,
    ) -> ConnectorConnection:
        registration = self.setup.provider_registry.get(provider_key.strip().lower())
        if registration is None:
            raise KeySignInError("provider_not_found", "This source does not exist.")
        payload = key_payload(registration, credentials)
        try:
            chosen = checked_changes(registration, config)
        except SettingsError as exc:
            raise KeySignInError("settings_not_valid", str(exc)) from exc
        if collection_id is not None:
            try:
                await self.platform_service.require_collection(
                    session, organization_id, collection_id
                )
            except ConnectorBoundaryError as exc:
                raise KeySignInError("collection_not_found", "Collection not found.") from exc
        await self._try(
            session,
            registration,
            payload,
            chosen,
            organization_id=organization_id,
            user_id=user_id,
        )
        connection = await self.platform_service.create_connection(
            session,
            organization_id=organization_id,
            provider_key=registration.key,
            display_name=display_name or registration.display_name,
            collection_id=collection_id,
            created_by_user_id=user_id,
            auth_config={"provider_key": registration.key},
        )
        await self._store(session, connection, registration, payload, chosen)
        await self._audit(
            session, ConnectorAuditAction.key_connected, registration, connection, user_id
        )
        return connection

    async def reconnect(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        connection_id: UUID,
        credentials: Mapping[str, SecretStr],
    ) -> ConnectorConnection:
        connection = await self._connection(session, organization_id, connection_id)
        registration = self.setup.provider_registry.require(connection.provider.key)
        payload = key_payload(registration, credentials)
        kept = await self._settings(session, connection)
        await self._try(
            session,
            registration,
            payload,
            kept,
            organization_id=organization_id,
            user_id=user_id,
            connection_id=connection_id,
        )
        # The check took a while: the connection may be gone, its settings may have changed.
        connection = await self._connection(session, organization_id, connection_id)
        await self.platform_service.repository.lock_connection(session, connection_id=connection.id)
        kept = await self._settings(session, connection)
        await self._store(session, connection, registration, payload, kept)
        # The new key may open other files than the old one did.
        await self.planner.require_full_pass(
            session, organization_id=organization_id, connection_id=connection.id
        )
        await self._audit(
            session, ConnectorAuditAction.key_reconnected, registration, connection, user_id
        )
        return connection

    async def _connection(
        self, session: AsyncSession, organization_id: UUID, connection_id: UUID
    ) -> ConnectorConnection:
        try:
            return await self.platform_service.require_connection(
                session, organization_id, connection_id
            )
        except ConnectorBoundaryError as exc:
            raise KeySignInError("connection_not_found", "Connection not found.") from exc

    async def _settings(
        self, session: AsyncSession, connection: ConnectorConnection
    ) -> dict[str, Any]:
        previous = await self.vault.repository.get_current_credential(
            session, organization_id=connection.organization_id, connection_id=connection.id
        )
        return dict(previous.metadata_json or {}) if previous is not None else {}

    async def _try(
        self,
        session: AsyncSession,
        registration: ProviderRegistration,
        payload: _Payload,
        chosen: dict[str, Any],
        *,
        organization_id: UUID,
        user_id: UUID,
        connection_id: UUID | None = None,
    ) -> None:
        """One small call with the key, before anything is stored."""
        # The provider can be slow: give the database connection back first.
        await session.commit()
        credential = {
            **payload.model_dump(),
            **chosen,
            "connection_scope": f"sign-in:{uuid4()}",
        }
        try:
            await with_deadline(
                self._first_call(registration, credential, organization_id),
                settings.connector_check_timeout_seconds,
            )
        except Exception as exc:
            error = _described(exc, registration, payload)
            await self.platform_service.audit_service.record(
                session,
                organization_id=organization_id,
                user_id=user_id,
                action=ConnectorAuditAction.key_connect_failed.value,
                resource_type="connector_connection",
                resource_id=connection_id,
                metadata={"provider_key": registration.key, "reason": error.code},
            )
            await session.commit()
            raise error from exc

    async def _first_call(
        self, registration: ProviderRegistration, credential: dict[str, Any], organization_id: UUID
    ) -> None:
        adapter = self.setup.adapter_registry.require(registration.key)
        if registration.source_field is not None:
            # What to sync is chosen after this, so there is nothing to list yet.
            await adapter.discover_sources(decrypted_credential=credential, page_size=1)
            return
        await adapter.list_items(
            organization_id=str(organization_id),
            connection_id=str(uuid4()),
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential,
            cursor={},
            page_size=1,
        )

    async def _store(
        self,
        session: AsyncSession,
        connection: ConnectorConnection,
        registration: ProviderRegistration,
        payload: _Payload,
        chosen: dict[str, Any],
    ) -> None:
        await self.vault.store(
            session,
            connection=connection,
            payload=payload,
            metadata={**chosen, "provider_key": registration.key},
            expires_at=self.setup.adapter_registry.require(registration.key).key_expires_at(
                payload.model_dump()
            ),
        )

    async def _audit(
        self,
        session: AsyncSession,
        action: ConnectorAuditAction,
        registration: ProviderRegistration,
        connection: ConnectorConnection,
        user_id: UUID,
    ) -> None:
        await self.platform_service.audit_service.record(
            session,
            organization_id=connection.organization_id,
            user_id=user_id,
            action=action.value,
            resource_type="connector_connection",
            resource_id=connection.id,
            metadata={"provider_key": registration.key},
        )


def key_payload(registration: ProviderRegistration, given: Mapping[str, SecretStr]) -> _Payload:
    if registration.sign_in is None:
        raise KeySignInError("no_key_sign_in", "This source is not connected with a key.")
    values = checked_values(registration.sign_in, given)
    if registration.capabilities.auth_type is ConnectorAuthType.api_token:
        return ApiTokenCredentialPayload(api_token=values[API_TOKEN_FIELD])
    return ServiceAccountCredentialPayload(service_account_json=values)


def checked_values(sign_in: ProviderKeySignIn, given: Mapping[str, SecretStr]) -> dict[str, str]:
    """Every declared field once and nothing else."""
    if set(given) - {field.name for field in sign_in.fields}:
        # The name is not repeated: somebody may have mixed up name and value.
        raise KeySignInError("fields_not_valid", "There is a field this source does not have.")
    values = {}
    for field in sign_in.fields:
        secret = given.get(field.name)
        value = secret.get_secret_value().strip() if secret is not None else ""
        if not value:
            raise KeySignInError("fields_not_valid", f"{field.title}: a value is needed.")
        if len(value) > field.max_length or (
            field.pattern is not None and re.fullmatch(field.pattern, value) is None
        ):
            raise KeySignInError("fields_not_valid", f"{field.title}: this is not a valid value.")
        values[field.name] = value
    return values


def _secrets(registration: ProviderRegistration, payload: _Payload) -> list[str]:
    if isinstance(payload, ApiTokenCredentialPayload):
        return [payload.api_token]
    fields = registration.sign_in.fields if registration.sign_in is not None else ()
    return [str(payload.service_account_json[field.name]) for field in fields if field.secret]


def _described(
    exc: Exception, registration: ProviderRegistration, payload: _Payload
) -> KeySignInError:
    if isinstance(exc, ConnectorRateLimitError):
        return KeySignInError(
            "source_busy",
            "The source is busy. Try again later.",
            retry_after_seconds=max(int(exc.retry_after_seconds), 1),
        )
    code, message = describe(exc)
    if any(secret in message for secret in _secrets(registration, payload)):
        message = "The source did not accept the key."
    return KeySignInError(_CODES.get(code, "key_check_failed"), message)
