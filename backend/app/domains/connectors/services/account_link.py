"""Members link their own account of a connected source by signing in there once.

The token of a member is used for one question ("who is this?") and given back. It is never
stored or logged; only the account id stays. The browser returns through the callback address
of the connections, but the sign-in counts only for the member who started it: their own
session has to finish it.
"""

from __future__ import annotations

import secrets
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.repositories.account_links import AccountLinkRepository
from app.domains.connectors.schemas.access import SourceAccessPolicy
from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.services.account_link_grants import SharedGrants
from app.domains.connectors.services.account_link_rules import (
    callback_url,
    new_state,
    state_hash,
    tenant_of,
)
from app.domains.connectors.services.account_link_sign_in import (
    CALL_SECONDS,
    AccountLinkError,
    LinkOffer,
    LinkSignIn,
    OwnAccountReader,
)
from app.domains.connectors.services.credential_vault import ConnectorCredentialError
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.oauth_lifecycle import (
    ConnectorOAuthLifecycleService,
    OAuthLifecycleError,
    find_oauth_client,
    pkce_challenge,
)
from app.domains.connectors.services.setup import ConnectorSetupService
from app.models.connector import ConnectorConnection
from app.models.connector_account_link import ConnectorAccountLink
from app.models.enums import ConnectorConnectionStatus
from app.workers.base_task import PermanentTaskError, TransientTaskError

# Which of these connections the caller may see; the access rules of the organization decide.
MaySee = Callable[[Sequence[ConnectorConnection]], Awaitable[set[UUID]]]


@dataclass(frozen=True)
class SourceStatus:
    connection_id: UUID
    display_name: str
    provider_key: str
    provider_name: str
    linked_at: datetime | None
    # The source gives the member's own verified address, so there is nothing to link.
    matched_by_address: bool
    can_link: bool


@dataclass(frozen=True)
class LinkStart:
    authorization_url: str
    expires_at: datetime


class AccountLinkService:
    def __init__(
        self,
        *,
        setup: ConnectorSetupService,
        lifecycle: ConnectorOAuthLifecycleService,
        links: AccountLinkRepository | None = None,
    ) -> None:
        self.setup = setup
        self.lifecycle = lifecycle
        self.links = links or AccountLinkRepository()
        self.grants = SharedGrants(setup=setup, lifecycle=lifecycle, links=self.links)
        self.accounts = OwnAccountReader(lifecycle=lifecycle, adapters=setup.adapter_registry)

    async def sources(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        is_admin: bool,
        may_see: MaySee,
    ) -> list[SourceStatus]:
        """Where the member linked an account, or could. A linked source always stays in the
        list, so that the link can be removed."""
        found = []
        stored = await self.links.sources_of(
            session, organization_id=organization_id, user_id=user_id
        )
        shown = await may_see([source.connection for source in stored])
        kept_out: dict[str, bool] = {}
        for source in stored:
            connection, linked = source.connection, source.linked_at is not None
            registration = self.setup.provider_registry.get(connection.provider.key)
            offered = registration is not None and self._is_offered(connection, registration)
            if offered and registration is not None and not linked:
                if registration.key not in kept_out:
                    kept_out[registration.key] = await self.grants.keep_out(
                        session,
                        registration,
                        organization_id=organization_id,
                        user_id=user_id,
                        is_admin=is_admin,
                    )
                offered = connection.id in shown and not kept_out[registration.key]
            if not linked and not offered:
                continue
            found.append(
                SourceStatus(
                    connection_id=connection.id,
                    display_name=connection.display_name,
                    provider_key=connection.provider.key,
                    provider_name=connection.provider.display_name,
                    linked_at=source.linked_at,
                    matched_by_address=source.matched_by_address,
                    can_link=not linked,
                )
            )
        return found

    async def start(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        user_id: UUID,
        is_admin: bool,
        may_see: MaySee,
        now: datetime | None = None,
    ) -> LinkStart:
        connection = await self.setup.repository.get_connection(
            session, organization_id=organization_id, connection_id=connection_id
        )
        if connection is None or connection_id not in await may_see([connection]):
            raise AccountLinkError("connection_not_found")
        offer = await self._offer(session, organization_id, connection_id)
        if await self.grants.keep_out(
            session,
            offer.registration,
            organization_id=organization_id,
            user_id=user_id,
            is_admin=is_admin,
        ):
            raise AccountLinkError("not_needed")
        if await self.links.get(
            session, organization_id=organization_id, connection_id=connection_id, user_id=user_id
        ):
            raise AccountLinkError("already_linked")
        values = await self._values(session, offer, organization_id, connection_id)
        try:
            endpoint = offer.oauth.resolve_endpoint(
                offer.oauth.authorization_endpoint, {**offer.metadata, **values}
            )
        except ValueError as exc:
            raise AccountLinkError("not_offered") from exc

        state = new_state(secrets.token_urlsafe(32))
        redirect_uri = callback_url(offer.client)
        expires_at = (now or datetime.now(UTC)) + timedelta(
            seconds=self.lifecycle.state_ttl_seconds
        )
        scopes = list(offer.oauth.default_scopes)
        config: dict[str, Any] = {
            "tenant": tenant_of(offer.registration, offer.metadata),
            "values": values,
        }
        link = offer.registration.account_link
        if link is not None and link.shares_grant:
            config["connected"] = await self.grants.connected_accounts(
                session, offer.registration, organization_id=organization_id
            )
        query = {
            "response_type": "code",
            "client_id": offer.client.client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            **offer.oauth.additional_authorization_params,
        }
        if scopes:
            query["scope"] = offer.oauth.scope_separator.join(scopes)
        if offer.oauth.use_pkce:
            verifier = secrets.token_urlsafe(64)
            config["proof"] = self.lifecycle.vault.cipher.encrypt(verifier).ciphertext
            query |= {
                "code_challenge": pkce_challenge(verifier),
                "code_challenge_method": "S256",
            }
        await self.setup.repository.create_oauth_state(
            session,
            organization_id=organization_id,
            provider_key=offer.registration.key,
            state_hash=state_hash(state),
            redirect_uri=redirect_uri,
            requested_scopes=scopes,
            expires_at=expires_at,
            created_by_user_id=user_id,
            connection_id=connection_id,
            config=config,
        )
        await session.commit()
        return LinkStart(f"{endpoint}?{urlencode(query)}", expires_at)

    async def complete(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        state: str,
        code: str | None,
        now: datetime | None = None,
    ) -> UUID:
        """The connection the member's account is linked to now."""
        current_time = now or datetime.now(UTC)
        sign_in = await self._claim(
            session,
            organization_id=organization_id,
            user_id=user_id,
            state=state,
            now=current_time,
        )
        connection_id = sign_in.connection_id
        try:
            if not code:
                raise AccountLinkError("sign_in_cancelled")
            offer = await self._offer(session, organization_id, connection_id, sign_in)
            if await self.grants.keep_out(
                session,
                offer.registration,
                organization_id=organization_id,
                user_id=user_id,
                is_admin=False,
            ):
                raise AccountLinkError("not_needed")
            # Providers can be slow: give the database connection back first.
            await session.commit()
            account = await self.accounts.read(offer, sign_in, state, code)
            await self.setup.repository.lock_connection(session, connection_id=connection_id)
            # The sign-in took a while: everything may have changed.
            await self._offer(session, organization_id, connection_id, sign_in)
            if not await self.links.is_active_member(
                session, organization_id=organization_id, user_id=user_id
            ):
                raise AccountLinkError("invalid_state")
            await self._save(session, organization_id, connection_id, user_id, account)
        except AccountLinkError as exc:
            await self._audit(
                session,
                ConnectorAuditAction.account_link_failed,
                organization_id=organization_id,
                connection_id=connection_id,
                user_id=user_id,
                metadata={"provider_key": sign_in.provider_key, "reason": exc.code},
            )
            await session.commit()
            raise
        await self._audit(
            session,
            ConnectorAuditAction.account_linked,
            organization_id=organization_id,
            connection_id=connection_id,
            user_id=user_id,
            metadata={"provider_key": sign_in.provider_key},
        )
        await session.commit()
        return connection_id

    async def remove(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID, user_id: UUID
    ) -> None:
        """Also for a source that no longer offers links. Nothing to remove is fine."""
        connection = await self.setup.repository.get_connection(
            session, organization_id=organization_id, connection_id=connection_id
        )
        if connection is None:
            raise AccountLinkError("connection_not_found")
        if await self.links.remove(
            session, organization_id=organization_id, connection_id=connection_id, user_id=user_id
        ):
            await self._audit(
                session,
                ConnectorAuditAction.account_unlinked,
                organization_id=organization_id,
                connection_id=connection_id,
                user_id=user_id,
                metadata={"provider_key": connection.provider.key},
            )
        await session.commit()

    def _is_offered(
        self, connection: ConnectorConnection, registration: ProviderRegistration
    ) -> bool:
        return (
            registration.account_link is not None
            and connection.status != ConnectorConnectionStatus.revoked.value
            and connection.source_access_policy == SourceAccessPolicy.enforced.value
            and find_oauth_client(self.lifecycle.oauth_client_settings, registration.key)
            is not None
        )

    async def _offer(
        self,
        session: AsyncSession,
        organization_id: UUID,
        connection_id: UUID,
        sign_in: LinkSignIn | None = None,
    ) -> LinkOffer:
        """The connection, if accounts can be linked; with ``sign_in``: still the same tenant."""
        connection = await self.setup.repository.get_connection(
            session, organization_id=organization_id, connection_id=connection_id
        )
        if connection is None:
            raise AccountLinkError("connection_not_found")
        await session.refresh(connection, ["status", "source_access_policy"])
        registration = self.setup.provider_registry.get(connection.provider.key)
        credential = await self.setup.repository.get_current_credential(
            session, organization_id=organization_id, connection_id=connection_id
        )
        client = find_oauth_client(self.lifecycle.oauth_client_settings, connection.provider.key)
        if (
            registration is None
            or client is None
            or registration.oauth is None
            or registration.account_link is None
            or credential is None
            or not self._is_offered(connection, registration)
        ):
            raise AccountLinkError("not_offered")
        metadata = dict(credential.metadata_json or {})
        if sign_in is not None and sign_in.config.get("tenant") != tenant_of(
            registration, metadata
        ):
            raise AccountLinkError("invalid_state")
        oauth = registration.account_link.oauth(registration.oauth)
        return LinkOffer(connection, registration, oauth, client, metadata)

    async def _values(
        self, session: AsyncSession, offer: LinkOffer, organization_id: UUID, connection_id: UUID
    ) -> dict[str, str]:
        """What the sign-in needs to know from the source, such as the tenant."""
        link, key = offer.registration.account_link, offer.registration.key
        if link is None or not (link.endpoint_params or link.shares_grant):
            return {}
        try:
            _, credential = await self.setup.credential_for_call(
                session,
                organization_id=organization_id,
                connection_id=connection_id,
                lifecycle=self.lifecycle,
            )
            await session.commit()
            return await with_deadline(
                self.setup.adapter_registry.require(key).account_link_values(
                    decrypted_credential=credential
                ),
                CALL_SECONDS,
            )
        except (
            OAuthLifecycleError,
            ConnectorCredentialError,
            TransientTaskError,
            PermanentTaskError,
        ) as exc:
            # Nothing the member can repair; the admins see the state of the connection.
            raise AccountLinkError("source_unavailable") from exc

    async def _claim(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        state: str,
        now: datetime,
    ) -> LinkSignIn:
        """Use up the state. It counts for the member who started, in that organization."""
        row = await self.links.claim_state(session, state_hash=state_hash(state), now=now)
        sign_in = None
        if (
            row is not None
            and row.organization_id == organization_id
            and row.created_by_user_id == user_id
            and row.connection_id is not None
        ):
            sign_in = LinkSignIn(
                row.connection_id,
                row.provider_key,
                row.redirect_uri,
                list(row.requested_scopes_json or []),
                dict(row.config_json or {}),
            )
        # Used up even when the rest fails, and before the provider is asked.
        await session.commit()
        if sign_in is None:
            raise AccountLinkError("invalid_state")
        return sign_in

    async def _save(
        self,
        session: AsyncSession,
        organization_id: UUID,
        connection_id: UUID,
        user_id: UUID,
        account: str,
    ) -> None:
        link = ConnectorAccountLink(
            organization_id=organization_id,
            connection_id=connection_id,
            user_id=user_id,
            provider_user_id=account,
            linked_at=datetime.now(UTC),
        )
        if await self.links.add(session, link):
            return
        mine = await self.links.get(
            session, organization_id=organization_id, connection_id=connection_id, user_id=user_id
        )
        raise AccountLinkError("account_taken" if mine is None else "already_linked")

    async def _audit(
        self,
        session: AsyncSession,
        action: ConnectorAuditAction,
        *,
        organization_id: UUID,
        connection_id: UUID,
        user_id: UUID,
        metadata: dict[str, Any],
    ) -> None:
        """Who and which source, never which account."""
        await self.setup.audit_service.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action=action.value,
            resource_type="connector_connection",
            resource_id=connection_id,
            metadata=metadata,
        )
