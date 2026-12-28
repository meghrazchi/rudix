"""Registration metadata of the Microsoft Teams connector. No I/O."""

from __future__ import annotations

from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "microsoft-teams"

# Delegated scopes. ChannelMessage.Read.All and TeamMember.Read.All need admin consent.
_REQUIRED_SCOPES = (
    "User.Read",
    "Team.ReadBasic.All",
    "Channel.ReadBasic.All",
    "ChannelMessage.Read.All",
    "TeamMember.Read.All",
)

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Microsoft Teams",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deletions,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="messages_per_channel", max_requests=1, window_seconds=1),
            ProviderRateLimit(name="messages_per_tenant", max_requests=20, window_seconds=1),
        ),
        max_page_size=50,
        notes=(
            "Reads posts and replies of the chosen standard channels. Chats, private channels, "
            "and shared channels are never read. Only team members can find a thread."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "channel_ids": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 100,
                "title": "Channels",
                "description": "The team channels Rudix reads. Nothing is read without a choice.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": 12,
                "title": "How many months back",
                "description": "Conversations without activity in this time are left out.",
            },
        },
        "required": ["channel_ids"],
        "additionalProperties": False,
    },
    reports_access=True,
    source_field="channel_ids",
    app_console_url=(
        "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
    ),
    account_link=ProviderAccountLink(
        scopes=("User.Read",),
        # At the tenant of the connection: that is where guests have the listed id, and
        # nobody can sign in with an account that is not in it.
        authorization_endpoint=("https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"),
        token_endpoint="https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
        endpoint_params={"tenant": r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"},
    ),
    oauth=ProviderOAuthConfig(
        # Teams has no personal accounts, so only work and school accounts may sign in.
        authorization_endpoint=(
            "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize"
        ),
        token_endpoint="https://login.microsoftonline.com/organizations/oauth2/v2.0/token",
        revoke_endpoint=None,
        default_scopes=("offline_access", *_REQUIRED_SCOPES),
        required_scopes=_REQUIRED_SCOPES,
        # Microsoft does not list offline_access among the granted scopes.
        optional_scopes=("offline_access",),
        additional_authorization_params={"prompt": "select_account"},
    ),
)
