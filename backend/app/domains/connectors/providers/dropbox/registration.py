"""Dropbox provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

_SCOPES = ("account_info.read", "files.metadata.read", "files.content.read", "sharing.read")
# Only for team-linked connections (``team_linked_app``): a team admin must approve them.
_TEAM_SCOPES = ("groups.read", "team_data.member", "team_info.read")

REGISTRATION = ProviderRegistration(
    key="dropbox",
    display_name="Dropbox",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.delta_sync,
                ConnectorCapability.folders,
                ConnectorCapability.rate_limits,
            }
        ),
        max_page_size=2000,
    ),
    config_schema={
        "type": "object",
        "properties": {
            "folders": {
                "type": "array",
                "items": {"type": "string"},
                "title": "Folders",
                "description": "Folder paths (/Team/Docs) or folder ids to sync. Required.",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": ["pdf", "docx", "txt", "md", "csv", "json"]},
                "title": "File types",
                "description": "Allowed file extensions. Default: pdf, docx, txt.",
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "title": "Maximum file size (MB)",
                "description": "Larger files are not synced. Default: 25.",
            },
            "include_team_spaces": {
                "type": "boolean",
                "title": "Include team spaces",
                "description": "Read folder paths from the team space root.",
            },
            "team_linked_app": {
                "type": "boolean",
                "title": "Connected by a team admin",
                "description": "Needs the team scopes. Required to read group members.",
            },
        },
        "required": ["folders"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://www.dropbox.com/oauth2/authorize",
        token_endpoint="https://api.dropboxapi.com/oauth2/token",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        optional_scopes=_TEAM_SCOPES,
        additional_authorization_params={"token_access_type": "offline"},
        account_id_field="account_id",
    ),
)
