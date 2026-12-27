"""Dropbox provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.dropbox.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    MAX_MB,
)
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

_SCOPES = ("account_info.read", "files.metadata.read", "files.content.read", "sharing.read")
# Only for a team admin connecting for the whole team; needed to read group members.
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
                "description": "The Dropbox folders to sync.",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": ["pdf", "docx", "txt", "md", "csv", "json"]},
                "title": "File types",
                "description": "Which files to sync: pdf, docx, txt, md, csv, or json.",
                "default": list(DEFAULT_FILE_TYPES),
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_MB,
                "title": "Largest file size (MB)",
                "description": "Larger files are left out.",
                "default": DEFAULT_MAX_MB,
            },
            "include_team_spaces": {
                "type": "boolean",
                "title": "Include team folders",
                "description": "For company accounts with a shared team space.",
                "default": False,
            },
        },
        "required": ["folders"],
        "additionalProperties": False,
    },
    source_field="folders",
    reports_access=True,
    app_console_url="https://www.dropbox.com/developers/apps",
    account_link=ProviderAccountLink(
        # Without offline access: the token is not needed after one call.
        scopes=("account_info.read",),
        authorization_params={},
    ),
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://www.dropbox.com/oauth2/authorize",
        token_endpoint="https://api.dropboxapi.com/oauth2/token",
        revoke_endpoint="https://api.dropboxapi.com/2/auth/token/revoke",
        revoke_style="bearer_post",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        optional_scopes=_TEAM_SCOPES,
        additional_authorization_params={"token_access_type": "offline"},
        account_id_field="account_id",
    ),
)
