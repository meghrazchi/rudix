"""Setup of a connection after signing in: choose what to sync, everything else has defaults."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.services.audit_service import AuditLogService
from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.services.credential_vault import CredentialVault
from app.domains.connectors.services.oauth_lifecycle import ConnectorOAuthLifecycleService
from app.domains.connectors.services.provider_adapter import (
    SourcePage,
    SyncAdapterRegistry,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import (
    ProviderRegistry,
    default_provider_registry,
)
from app.domains.connectors.services.setup_schema import (
    SetupField,
    checked_changes,
    current_settings,
    missing_settings,
    setup_fields,
)
from app.models.connector import ConnectorConnection
from app.models.connector_credential import ConnectorCredential
from app.models.enums import ConnectorAuthType


class ConnectionNotReadyError(LookupError):
    """The connection does not exist in this organization, or nobody is signed in."""


@dataclass(frozen=True)
class ConnectionSetup:
    fields: list[SetupField]
    values: dict[str, Any]
    missing: list[str]
    has_source_list: bool
    source_alternatives: tuple[str, ...] = ()


class ConnectorSetupService:
    def __init__(
        self,
        *,
        repository: ConnectorRepository | None = None,
        provider_registry: ProviderRegistry | None = None,
        adapter_registry: SyncAdapterRegistry | None = None,
        vault: CredentialVault | None = None,
        audit_service: AuditLogService | None = None,
    ) -> None:
        self.repository = repository or ConnectorRepository()
        self.provider_registry = provider_registry or default_provider_registry
        self.adapter_registry = adapter_registry or default_sync_adapter_registry
        self.vault = vault or CredentialVault()
        self.audit_service = audit_service or AuditLogService()

    async def is_complete(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID
    ) -> bool:
        """False while something only the admin can decide is missing; no sync starts then."""
        _, registration, credential = await self._load(session, organization_id, connection_id)
        return not missing_settings(registration, credential.metadata_json)

    async def setup(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID
    ) -> ConnectionSetup:
        _, registration, credential = await self._load(session, organization_id, connection_id)
        return ConnectionSetup(
            fields=setup_fields(registration),
            values=current_settings(registration, credential.metadata_json),
            missing=missing_settings(registration, credential.metadata_json),
            has_source_list=registration.source_field is not None,
            source_alternatives=registration.source_alternatives,
        )

    async def change(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        user_id: UUID,
        settings: dict[str, Any],
    ) -> list[str]:
        """Store settings; returns what is still missing. Raises SettingsError."""
        connection, registration, credential = await self._load(
            session, organization_id, connection_id
        )
        changes = checked_changes(registration, settings)
        credential.metadata_json = {**(credential.metadata_json or {}), **changes}
        await session.flush()
        await self.audit_service.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action=ConnectorAuditAction.settings_changed.value,
            resource_type="connector_connection",
            resource_id=connection.id,
            # Names only: values can name customers, projects, or people.
            metadata={"provider": registration.key, "settings": sorted(changes)},
        )
        return missing_settings(registration, credential.metadata_json)

    async def sources(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        lifecycle: ConnectorOAuthLifecycleService,
        query: str | None,
        cursor: str | None,
        page_size: int,
    ) -> SourcePage:
        """What the signed-in person can choose from. Raises the adapter's errors."""
        registration, decrypted = await self.credential_for_call(
            session,
            organization_id=organization_id,
            connection_id=connection_id,
            lifecycle=lifecycle,
        )
        # The provider call can be slow: give the database connection back first.
        await session.commit()
        return await self.adapter_registry.require(registration.key).discover_sources(
            decrypted_credential=decrypted, query=query, cursor=cursor, page_size=page_size
        )

    async def credential_for_call(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        lifecycle: ConnectorOAuthLifecycleService,
    ) -> tuple[ProviderRegistration, dict[str, Any]]:
        """The credential an adapter gets, with a token that is still valid."""
        _, registration, credential = await self._load(session, organization_id, connection_id)
        if credential.auth_type == ConnectorAuthType.oauth2.value:
            await lifecycle.get_valid_oauth_payload(
                session, organization_id=organization_id, connection_id=connection_id
            )
            _, _, credential = await self._load(session, organization_id, connection_id)
        return registration, self.vault.decrypt(credential)

    async def _load(
        self, session: AsyncSession, organization_id: UUID, connection_id: UUID
    ) -> tuple[ConnectorConnection, ProviderRegistration, ConnectorCredential]:
        connection = await self.repository.get_connection(
            session, organization_id=organization_id, connection_id=connection_id
        )
        credential = await self.repository.get_current_credential(
            session, organization_id=organization_id, connection_id=connection_id
        )
        if connection is None or credential is None:
            raise ConnectionNotReadyError("connector connection not found or not signed in")
        return connection, self.provider_registry.require(connection.provider.key), credential
