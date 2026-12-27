"""Airtable provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.airtable.config import (
    BASE_PATTERN,
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    MAX_MB,
    MIME_TYPES,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "airtable"

_SCOPES = (
    "data.records:read",
    "data.recordComments:read",
    "schema.bases:read",
    "workspacesAndBases:read",
)
# Airtable grants it only to members of an Enterprise account; needed for members of user groups.
_ENTERPRISE_SCOPES = ("enterprise.groups:read",)

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Airtable",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.attachments,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="calls_per_second_per_base", max_requests=5, window_seconds=1),
        ),
        max_page_size=100,
        notes=(
            "Reads the records of the chosen bases with their comments and files. "
            "Only collaborators of a base find its records."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "base_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{BASE_PATTERN}$"},
                "title": "Bases",
                "description": "The Airtable bases to sync, with all their tables.",
            },
            "include_comments": {
                "type": "boolean",
                "default": True,
                "title": "Include comments on records",
            },
            "include_files": {
                "type": "boolean",
                "default": True,
                "title": "Include files attached to records",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": list(MIME_TYPES)},
                "default": list(DEFAULT_FILE_TYPES),
                "title": "File types",
                "description": "Which files to sync: pdf, docx, txt, md, csv, or json.",
            },
            "max_file_size_mb": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_MB,
                "default": DEFAULT_MAX_MB,
                "title": "Largest file size (MB)",
                "description": "Larger files are left out.",
            },
        },
        "required": ["base_ids"],
        "additionalProperties": False,
    },
    source_field="base_ids",
    reports_access=True,
    app_console_url="https://airtable.com/create/oauth",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://airtable.com/oauth2/v1/authorize",
        token_endpoint="https://airtable.com/oauth2/v1/token",
        token_endpoint_auth_method="client_secret_basic",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        optional_scopes=_ENTERPRISE_SCOPES,
        use_pkce=True,
        refresh_sends_scope=False,
    ),
)
