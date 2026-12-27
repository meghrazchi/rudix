"""Zoom in the provider catalog: sign-in, scopes, and settings. No I/O."""

from __future__ import annotations

from app.domains.connectors.providers.zoom.config import (
    DEFAULT_HISTORY_MONTHS,
    MAX_HISTORY_MONTHS,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

# Scopes of a user-managed app: they reach only the recordings of the person who signs in.
# The ``:admin`` forms, which open every recording of the account, are never accepted.
SCOPES = (
    "user:read:user",
    "cloud_recording:read:list_user_recordings",
    "cloud_recording:read:list_recording_files",
)

REGISTRATION = ProviderRegistration(
    key="zoom",
    display_name="Zoom",
    reports_access=True,
    app_console_url="https://marketplace.zoom.us/",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="light_pro", max_requests=30, window_seconds=1),
            ProviderRateLimit(name="medium_pro", max_requests=20, window_seconds=1),
        ),
        max_page_size=300,
        notes=(
            "Reads the transcripts of the cloud recordings of the person who signs in. Video, "
            "audio, chat, and AI summaries are never read. Only that person can find them."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "History (months)",
                "description": "Transcripts of older meetings are left out and removed.",
            },
        },
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://zoom.us/oauth/authorize",
        token_endpoint="https://zoom.us/oauth/token",
        # Zoom takes a token back only as a form with the client's basic auth, which no
        # ``revoke_style`` sends; see docs/connectors/zoom.md.
        revoke_endpoint=None,
        token_endpoint_auth_method="client_secret_basic",
        default_scopes=SCOPES,
        required_scopes=SCOPES,
        refresh_sends_scope=False,
    ),
)
