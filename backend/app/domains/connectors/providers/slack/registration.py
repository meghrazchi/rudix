"""Slack in the provider catalog: sign-in, scopes, and settings. No I/O."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

REQUIRED_SCOPES = ("channels:read", "channels:history", "users:read", "users:read.email")
FILE_SCOPES = ("files:read",)
PRIVATE_CHANNEL_SCOPES = ("groups:read", "groups:history")
_DEFAULT_SCOPES = (*REQUIRED_SCOPES, *FILE_SCOPES)

REGISTRATION = ProviderRegistration(
    key="slack",
    display_name="Slack",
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
                "description": "The channels to sync. Nothing is synced until you choose one.",
            },
            "include_private_channels": {
                "type": "boolean",
                "default": False,
                "title": "Include private channels",
                "description": (
                    "Also read chosen private channels. The Slack app needs the groups:read "
                    "and groups:history scopes. Only channel members can find the content."
                ),
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 60,
                "default": 12,
                "title": "History (months)",
                "description": "How far back messages are read.",
            },
            "include_files": {
                "type": "boolean",
                "default": True,
                "title": "Include shared files",
                "description": "Also read PDF, Word, and text files shared in the channels.",
            },
        },
        "required": ["channel_ids"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://slack.com/oauth/v2/authorize",
        token_endpoint="https://slack.com/api/oauth.v2.access",
        revoke_endpoint="https://slack.com/api/auth.revoke",
        token_endpoint_auth_method="client_secret_basic",
        default_scopes=_DEFAULT_SCOPES,
        required_scopes=REQUIRED_SCOPES,
        optional_scopes=(*FILE_SCOPES, *PRIVATE_CHANNEL_SCOPES),
        # Slack documents a comma-separated list; the shared sign-in joins scopes with spaces.
        # This replaces that value. Private channel scopes come from the app's own install
        # (Slack adds them to the same token), see docs/connectors/slack.md.
        additional_authorization_params={"scope": ",".join(_DEFAULT_SCOPES)},
        token_metadata_fields={"team_id": "team.id"},
        account_id_field="team.id",
    ),
)
