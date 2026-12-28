"""Slack in the provider catalog: sign-in, scopes, and settings. No I/O."""

from __future__ import annotations

from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

REQUIRED_SCOPES = (
    "channels:read",
    "channels:history",
    "users:read",
    "users:read.email",
    "files:read",
)
PRIVATE_CHANNEL_SCOPES = ("groups:read", "groups:history")

REGISTRATION = ProviderRegistration(
    key="slack",
    display_name="Slack",
    source_field="channel_ids",
    reports_access=True,
    app_console_url="https://api.slack.com/apps",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.attachments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(
                name="conversations_internal_app", max_requests=50, window_seconds=60
            ),
            ProviderRateLimit(name="conversations_unlisted_app", max_requests=1, window_seconds=60),
        ),
        max_page_size=200,
        notes=(
            "Reads the chosen channels of one Slack workspace: one document per thread, and one "
            "per day for messages without replies. Direct messages are never read. Invite the "
            "app to every chosen channel."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "channel_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[CG][A-Z0-9]{2,63}$"},
                "minItems": 1,
                "title": "Channels",
                "description": "The channels Rudix reads. Nothing is read until you choose one.",
            },
            "include_private_channels": {
                "type": "boolean",
                "default": False,
                "title": "Include private channels",
                "description": (
                    "Also show private channels in the list. Only their members can find the "
                    "content. The Slack app needs extra permissions for this."
                ),
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 60,
                "default": 12,
                "title": "History (months)",
                "description": "Older messages are left out.",
            },
        },
        "required": ["channel_ids"],
        "additionalProperties": False,
    },
    account_link=ProviderAccountLink(
        # "Sign in with Slack"; its scope cannot be mixed with others.
        scopes=("openid",),
        authorization_endpoint="https://slack.com/openid/connect/authorize",
        token_endpoint="https://slack.com/api/openid.connect.token",
        token_endpoint_auth_method="client_secret_post",
    ),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://slack.com/oauth/v2/authorize",
        token_endpoint="https://slack.com/api/oauth.v2.access",
        revoke_endpoint="https://slack.com/api/auth.revoke",
        token_endpoint_auth_method="client_secret_basic",
        default_scopes=REQUIRED_SCOPES,
        required_scopes=REQUIRED_SCOPES,
        optional_scopes=PRIVATE_CHANNEL_SCOPES,
        scope_separator=",",
        token_metadata_fields={"team_id": "team.id"},
        account_id_field="team.id",
    ),
)
