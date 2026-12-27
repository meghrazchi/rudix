"""Box registration: metadata only, no I/O."""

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
                "title": "Folder IDs",
                "description": "Box folders to index, with their subfolders. 0 is not allowed.",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": ["pdf", "docx", "txt", "csv", "json"]},
                "title": "File types",
                "description": "Default: pdf, docx, txt, csv.",
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "title": "Maximum file size (MB)",
                "description": "Never above the upload limit of this installation.",
            },
        },
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://account.box.com/api/oauth2/authorize",
        token_endpoint="https://api.box.com/oauth2/token",
        revoke_endpoint="https://api.box.com/oauth2/revoke",
        default_scopes=("root_readonly",),
        required_scopes=("root_readonly",),
        # root_readwrite: Box requires it to download content. manage_groups: group members.
        optional_scopes=("root_readwrite", "manage_groups"),
    ),
)
