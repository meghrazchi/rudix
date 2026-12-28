"""Sources that keep one permission per account and app (``shares_grant``).

There a second sign-in with an account that a connection uses, or giving its token back, ends the
connection. So these people and these accounts cannot be linked.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.connectors.repositories.account_links import AccountLinkRepository
from app.domains.connectors.schemas.connectors import ProviderRegistration
from app.domains.connectors.services.account_link_rules import SIGNED_IN_BY
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.oauth_lifecycle import ConnectorOAuthLifecycleService
from app.domains.connectors.services.setup import ConnectorSetupService

_logger = get_logger("connectors.account_link")
_CALL_SECONDS = 15.0


class SharedGrants:
    def __init__(
        self,
        *,
        setup: ConnectorSetupService,
        lifecycle: ConnectorOAuthLifecycleService,
        links: AccountLinkRepository,
    ) -> None:
        self.setup = setup
        self.lifecycle = lifecycle
        self.links = links

    async def keep_out(
        self,
        session: AsyncSession,
        registration: ProviderRegistration,
        *,
        organization_id: UUID,
        user_id: UUID,
        is_admin: bool,
    ) -> bool:
        """Owners and admins see everything anyway. Others are kept out when they made a
        connection of this provider or did its latest sign-in."""
        link = registration.account_link
        if link is None or not link.shares_grant:
            return False
        if is_admin:
            return True
        person = str(user_id)
        return any(
            person in (str(connection.created_by_user_id), (metadata or {}).get(SIGNED_IN_BY))
            for connection, metadata in await self.links.live_connections(
                session, organization_id=organization_id, provider_key=registration.key
            )
        )

    async def connected_accounts(
        self, session: AsyncSession, registration: ProviderRegistration, *, organization_id: UUID
    ) -> list[str] | None:
        """The accounts the connections of this provider use; None when one is not known.

        Asked before the member signs in: afterwards a connection may no longer answer.
        """
        adapter = self.setup.adapter_registry.require(registration.key)
        connections = await self.links.live_connections(
            session, organization_id=organization_id, provider_key=registration.key
        )
        ids = [connection.id for connection, metadata in connections if metadata is not None]
        found: list[str] = []
        is_known = True
        for connection_id in ids:
            try:
                _, credential = await self.setup.credential_for_call(
                    session,
                    organization_id=organization_id,
                    connection_id=connection_id,
                    lifecycle=self.lifecycle,
                )
                await session.commit()
                account = await with_deadline(self._ask(adapter, credential), _CALL_SECONDS)
            except Exception as exc:
                # A source that does not work now is no reason to stop everybody else.
                _logger.warning(
                    "connector.account_link.connected_account_unknown",
                    provider_key=registration.key,
                    error=type(exc).__name__,
                )
                account = None
            if account:
                found.append(account)
            else:
                is_known = False
        return found if is_known else None

    @staticmethod
    async def _ask(adapter: Any, credential: dict[str, Any]) -> str | None:
        values = await adapter.account_link_values(decrypted_credential=credential)
        account: str | None = await adapter.read_own_account(
            decrypted_credential={**credential, **values}, sign_in={}
        )
        return (account or "").strip() or None
