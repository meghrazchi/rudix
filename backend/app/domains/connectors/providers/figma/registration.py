"""Figma registration: metadata only, no I/O."""

from app.domains.connectors.providers.figma.config import MAX_SOURCES
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

_SCOPES = (
    "current_user:read",
    "file_comments:read",
    "file_content:read",
    "file_metadata:read",
    "folders:read",
)

REGISTRATION = ProviderRegistration(
    key="figma",
    display_name="Figma",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.files,
                ConnectorCapability.folders,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deletions,
                ConnectorCapability.deep_links,
                ConnectorCapability.rate_limits,
            }
        ),
        # A Dev or Full seat on the smallest plan; View and Collab seats get far less.
        rate_limits=(
            ProviderRateLimit(name="figma_tier_1", max_requests=10, window_seconds=60),
            ProviderRateLimit(name="figma_tier_2", max_requests=25, window_seconds=60),
            ProviderRateLimit(name="figma_tier_3", max_requests=50, window_seconds=60),
        ),
        max_page_size=100,
        notes=(
            "Reads the text of design and FigJam files and their comments. Sign in with a Dev "
            "or Full seat: Figma lets View and Collab seats read about 20 files a month. Figma "
            "does not tell apps who may open a file, so synced files stay closed until an "
            "administrator decides who may read them."
        ),
    ),
    config_schema={
        "type": "object",
        "required": ["sources"],
        "properties": {
            "sources": {
                "type": "array",
                "items": {"type": "string", "maxLength": 512},
                "minItems": 1,
                "maxItems": MAX_SOURCES,
                "title": "Teams and folders",
                "description": (
                    "Paste the link of your Figma team page into the search box, then choose "
                    "the whole team or some of its folders (projects)."
                ),
            },
            "include_comments": {
                "type": "boolean",
                "default": True,
                "title": "Comments",
                "description": "Also search the comments on the files.",
            },
        },
    },
    source_field="sources",
    app_console_url="https://www.figma.com/developers/apps",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://www.figma.com/oauth",
        token_endpoint="https://api.figma.com/v1/oauth/token",
        token_endpoint_auth_method="client_secret_basic",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        use_pkce=True,
        refresh_sends_scope=False,
        account_id_field="user_id_string",
    ),
)
