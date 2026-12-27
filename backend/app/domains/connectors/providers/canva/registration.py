"""Canva registration: metadata only, no I/O."""

from app.domains.connectors.providers.canva.config import (
    DEFAULT_MAX_MB,
    MAX_FOLDERS,
    MAX_MB,
)
from app.domains.connectors.schemas.connectors import (
    ConnectedAccountRequest,
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

_SCOPES = ("design:content:read", "folder:read")

REGISTRATION = ProviderRegistration(
    key="canva",
    display_name="Canva",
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
        rate_limits=(
            ProviderRateLimit(name="folder_items", max_requests=100, window_seconds=60),
            ProviderRateLimit(name="export_jobs", max_requests=20, window_seconds=60),
            ProviderRateLimit(name="exports_per_day", max_requests=500, window_seconds=86_400),
        ),
        max_page_size=100,
        notes=(
            "Reads the text of the designs in the chosen folders through PDF or CSV export. "
            "Comments are not read. Canva does not tell apps who may open a design, so synced "
            "files stay closed until an administrator decides who may read them. Canva allows "
            "500 exports a day for each person, so a large first sync takes several days."
        ),
    ),
    config_schema={
        "type": "object",
        "required": ["folder_ids"],
        "properties": {
            "folder_ids": {
                "type": "array",
                "items": {"type": "string", "maxLength": 512},
                "minItems": 1,
                "maxItems": MAX_FOLDERS,
                "title": "Folders",
                "description": (
                    "The folders to sync, with their subfolders. To add a folder shared with "
                    "you, paste its link into the search box."
                ),
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_MB,
                "default": DEFAULT_MAX_MB,
                "title": "Largest file size (MB)",
                "description": "Designs whose export is larger are left out.",
            },
        },
    },
    source_field="folder_ids",
    app_console_url="https://www.canva.com/developers/apps",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://www.canva.com/api/oauth/authorize",
        token_endpoint="https://api.canva.com/rest/v1/oauth/token",
        revoke_endpoint="https://api.canva.com/rest/v1/oauth/revoke",
        token_endpoint_auth_method="client_secret_basic",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        use_pkce=True,
        refresh_sends_scope=False,
        connected_account=ConnectedAccountRequest(
            endpoint="https://api.canva.com/rest/v1/users/me",
            fields={
                "canva_team_id": "team_user.team_id",
                "canva_user_id": "team_user.user_id",
            },
        ),
    ),
)
