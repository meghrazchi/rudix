"""How a member proves which account of a source is theirs: one sign-in, asking for little."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

if TYPE_CHECKING:
    from app.domains.connectors.schemas.connectors import ProviderOAuthConfig


class ProviderAccountLink(BaseModel):
    """What differs from the sign-in of the connection. The app at the provider is the same."""

    model_config = ConfigDict(frozen=True)

    # The least that names the account. Empty: no scope is sent (the app decides, or the
    # provider has none).
    scopes: tuple[str, ...] = ()
    # Only for providers with other addresses for this sign-in (Slack), or where the tenant
    # must be part of the address (Microsoft).
    authorization_endpoint: str | None = Field(default=None, pattern=r"^https://")
    token_endpoint: str | None = Field(default=None, pattern=r"^https://")
    token_endpoint_auth_method: Literal["client_secret_post", "client_secret_basic"] | None = None
    # More ``{name}`` parts of these addresses, as in ``ProviderOAuthConfig``. The values come
    # from ``account_link_values`` of the adapter.
    endpoint_params: dict[str, str] = Field(default_factory=dict)
    # Replaces the parameters of the connection's sign-in; None keeps them.
    authorization_params: dict[str, str] | None = None
    # The provider keeps one permission per account and app, so a second sign-in of the account
    # that made the connection would end the sync. That person must not link.
    shares_grant: bool = False

    def oauth(self, connection: ProviderOAuthConfig) -> ProviderOAuthConfig:
        """The sign-in of a member, on top of the sign-in of the connection."""
        changes: dict[str, Any] = {
            name: value
            for name in ("authorization_endpoint", "token_endpoint", "token_endpoint_auth_method")
            if (value := getattr(self, name)) is not None
        }
        if self.authorization_params is not None:
            changes["additional_authorization_params"] = dict(self.authorization_params)
        return connection.model_copy(
            update={
                **changes,
                "endpoint_params": {**connection.endpoint_params, **self.endpoint_params},
                "default_scopes": self.scopes,
                "required_scopes": self.scopes,
                "optional_scopes": (),
            }
        )
