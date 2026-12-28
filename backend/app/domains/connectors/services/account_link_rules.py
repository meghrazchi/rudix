"""Rules that the link flow shares with the sign-in of a connection."""

from __future__ import annotations

import hashlib
from typing import Any

from app.core.config import ConnectorOAuthClientSettings, settings
from app.domains.connectors.schemas.connectors import ProviderRegistration

CALLBACK_PATH = "/connectors/oauth/callback"
# In the metadata of a credential: the member who did this sign-in of the connection.
SIGNED_IN_BY = "signed_in_by"
_STATE_PREFIX = "link_"
_STATE_DOMAIN = "connector-account-link:"


def new_state(token: str) -> str:
    return f"{_STATE_PREFIX}{token}"


def is_link_state(state: str) -> bool:
    """Only where the browser goes next; what counts is that the hashes differ."""
    return state.startswith(_STATE_PREFIX)


def state_hash(state: str) -> str:
    """Not the hash of a connection's sign-in state, so neither callback finds the other's."""
    return hashlib.sha256(f"{_STATE_DOMAIN}{state}".encode()).hexdigest()


def callback_url(client: ConnectorOAuthClientSettings) -> str:
    """The address the operator registered at the provider for connections."""
    if client.redirect_uri is not None:
        return str(client.redirect_uri)
    return f"{str(settings.api_base_url).rstrip('/')}{settings.api_prefix}{CALLBACK_PATH}"


def tenant_of(
    registration: ProviderRegistration, metadata: dict[str, Any] | None
) -> dict[str, str]:
    """The workspace or host a connection reads. Ids of people are only valid within it."""
    if registration.oauth is None:
        return {}
    account = registration.oauth.connected_account
    names = {
        *registration.oauth.endpoint_params,
        *registration.oauth.token_metadata_fields,
        *(account.fields if account is not None else ()),
    }
    return {name: str((metadata or {}).get(name) or "") for name in sorted(names)}
