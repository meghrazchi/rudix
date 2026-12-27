"""One question to a provider: which account just signed in?

The token of a member lives in ``OwnAccountReader`` only. It is given back at the end and
is never stored or logged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.core.config import ConnectorOAuthClientSettings
from app.core.logging import get_logger
from app.domains.connectors.schemas.connectors import ProviderOAuthConfig, ProviderRegistration
from app.domains.connectors.schemas.credentials import OAuthCredentialPayload, OAuthTokenResponse
from app.domains.connectors.services.deadline import with_deadline
from app.domains.connectors.services.oauth_lifecycle import (
    ConnectorOAuthLifecycleService,
    OAuthLifecycleError,
    OAuthUnavailableError,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorRateLimitError,
    SyncAdapterRegistry,
)
from app.models.connector import ConnectorConnection
from app.workers.base_task import TransientTaskError

_logger = get_logger("connectors.account_link")
CALL_SECONDS = 30.0
_REVOKE_SECONDS = 10.0
_MAX_ID_LENGTH = 255

_MESSAGES = {
    "connection_not_found": "Connection not found.",
    "not_offered": "Accounts cannot be linked for this source.",
    "not_needed": "Your sign-in already connects this source.",
    "already_linked": "You linked an account of this source already. Remove it first.",
    "invalid_state": "This sign-in is no longer valid. Start again.",
    "sign_in_cancelled": "The sign-in was not finished.",
    "sign_in_failed": "The source did not accept the sign-in. Start again.",
    "account_not_usable": (
        "This account cannot be linked. Use your own account of the connected workspace."
    ),
    "account_taken": "This account is already linked by another member.",
    "source_busy": "The source is busy. Try again later.",
    "source_unavailable": "The source did not answer. Try again later.",
}


class AccountLinkError(ValueError):
    """Nothing was linked. The message is safe to show."""

    def __init__(self, code: str, *, retry_after_seconds: int | None = None) -> None:
        super().__init__(_MESSAGES[code])
        self.code = code
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class LinkOffer:
    connection: ConnectorConnection
    registration: ProviderRegistration
    oauth: ProviderOAuthConfig
    client: ConnectorOAuthClientSettings
    metadata: dict[str, Any]


@dataclass(frozen=True)
class LinkSignIn:
    """What is needed of a used state; no database object, because the session is given back."""

    connection_id: UUID
    provider_key: str
    redirect_uri: str
    scopes: list[str]
    config: dict[str, Any]


class OwnAccountReader:
    def __init__(
        self, *, lifecycle: ConnectorOAuthLifecycleService, adapters: SyncAdapterRegistry
    ) -> None:
        self.lifecycle = lifecycle
        self.adapters = adapters

    async def read(self, offer: LinkOffer, sign_in: LinkSignIn, state: str, code: str) -> str:
        """The id of the account that signed in, or ``AccountLinkError``."""
        key = offer.registration.key
        try:
            account = await self._ask(offer, sign_in, state, code)
        except ConnectorRateLimitError as exc:
            raise AccountLinkError(
                "source_busy", retry_after_seconds=max(int(exc.retry_after_seconds), 1)
            ) from exc
        except (OAuthUnavailableError, TransientTaskError) as exc:
            raise AccountLinkError("source_unavailable") from exc
        except OAuthLifecycleError as exc:
            raise AccountLinkError("sign_in_failed") from exc
        except Exception as exc:
            _logger.warning(
                "connector.account_link.account_unreadable",
                provider_key=key,
                error=type(exc).__name__,
            )
            raise AccountLinkError("account_not_usable") from exc
        if account in (sign_in.config.get("connected") or ()):
            raise AccountLinkError("not_needed")
        if not account or len(account) > _MAX_ID_LENGTH:
            raise AccountLinkError("account_not_usable")
        return account

    async def _ask(
        self, offer: LinkOffer, sign_in: LinkSignIn, state: str, code: str
    ) -> str | None:
        """The token does not leave this method."""
        key = offer.registration.key
        config = {**offer.metadata, **sign_in.config.get("values", {})}
        answer = await with_deadline(
            self._exchange(offer, sign_in, state, code, config), CALL_SECONDS
        )
        account: str | None = None
        try:
            found = await with_deadline(
                self.adapters.require(key).read_own_account(
                    decrypted_credential={**config, "access_token": answer.access_token},
                    sign_in={**answer.metadata, "account_id": answer.provider_account_id},
                ),
                CALL_SECONDS,
            )
            account = (found or "").strip()
            return account
        finally:
            if _may_give_back(offer, sign_in, account):
                await self._give_back(key, answer, config)

    async def _exchange(
        self, offer: LinkOffer, sign_in: LinkSignIn, state: str, code: str, config: dict[str, Any]
    ) -> OAuthTokenResponse:
        client = self.lifecycle.token_client
        if client is None:
            raise OAuthLifecycleError("OAuth token client is not configured")
        extra: dict[str, Any] = {"config": config, "state": state, "oauth": offer.oauth}
        if proof := sign_in.config.get("proof"):
            extra["code_verifier"] = self.lifecycle.vault.cipher.decrypt(proof)
        return await client.exchange_code(
            provider_key=offer.registration.key,
            code=code,
            redirect_uri=sign_in.redirect_uri,
            scopes=sign_in.scopes,
            **extra,
        )

    async def _give_back(
        self, provider_key: str, answer: OAuthTokenResponse, config: dict[str, Any]
    ) -> None:
        """Best effort: Rudix forgets the token either way."""
        payload = OAuthCredentialPayload(
            access_token=answer.access_token, refresh_token=answer.refresh_token
        )
        try:
            await with_deadline(
                self.lifecycle.revoke_tokens(
                    provider_key=provider_key, payload=payload, config=config
                ),
                _REVOKE_SECONDS,
            )
        except Exception as exc:
            _logger.warning(
                "connector.account_link.token_not_given_back",
                provider_key=provider_key,
                error=type(exc).__name__,
            )


def _may_give_back(offer: LinkOffer, sign_in: LinkSignIn, account: str | None) -> bool:
    """Where giving a token back ends the permission of the whole account, only when it is
    certain that no connection uses the account."""
    link = offer.registration.account_link
    if link is None or not link.shares_grant:
        return True
    connected = sign_in.config.get("connected")
    return bool(account) and connected is not None and account not in connected
