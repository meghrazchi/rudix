"""Box registration: metadata only, no I/O."""

from app.domains.connectors.providers.box.config import DEFAULT_MAX_MB, DEFAULT_TYPES
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

REGISTRATION = ProviderRegistration(
    key="box",
    display_name="Box",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.files,
                ConnectorCapability.folders,
                ConnectorCapability.acls,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deletions,
                ConnectorCapability.deep_links,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(ProviderRateLimit(name="box_user", max_requests=1000, window_seconds=60),),
        max_page_size=100,
        notes=(
            "Indexes PDF, DOCX, TXT, CSV, and JSON files of the chosen folders. Box documents "
            "that downloading file content needs the root_readwrite scope; Rudix never writes."
        ),
    ),
    config_schema={
        "type": "object",
        "required": ["folder_ids"],
        "properties": {
            "folder_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[1-9][0-9]{0,19}$"},
                "minItems": 1,
                "maxItems": 100,
                "title": "Folders",
                "description": "The folders to search, including everything inside them.",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": ["pdf", "docx", "txt", "csv", "json"]},
                "minItems": 1,
                "default": list(DEFAULT_TYPES),
                "title": "File types",
                "description": "Which kinds of files to search.",
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "default": DEFAULT_MAX_MB,
                "title": "Largest file (MB)",
                "description": "Bigger files are left out, as are files above the upload limit.",
            },
        },
    },
    source_field="folder_ids",
    app_console_url="https://account.box.com/developers/console",
    account_link=ProviderAccountLink(
        # Box has no scope for only the account; this one is the smallest it offers.
        scopes=("root_readonly",)
    ),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://account.box.com/api/oauth2/authorize",
        token_endpoint="https://api.box.com/oauth2/token",
        revoke_endpoint="https://api.box.com/oauth2/revoke",
        default_scopes=("root_readonly",),
        required_scopes=("root_readonly",),
        # root_readwrite: Box requires it to download content. manage_groups: group members.
        optional_scopes=("root_readwrite", "manage_groups"),
        # Box documents no scope parameter for a refresh.
        refresh_sends_scope=False,
    ),
)
