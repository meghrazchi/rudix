"""Google Cloud Storage provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.google_cloud_storage.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    MAX_MB,
    MIME_TYPES,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

_SCOPE = "https://www.googleapis.com/auth/devstorage.read_only"

REGISTRATION = ProviderRegistration(
    key="google_cloud_storage",
    display_name="Google Cloud Storage",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        max_page_size=1000,
    ),
    config_schema={
        "type": "object",
        "properties": {
            "buckets": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 1,
                "title": "Bucket",
                "description": "The bucket to sync. Search for its name or for a project ID.",
            },
            "prefix": {
                "type": "string",
                "maxLength": 1024,
                "title": "Folder",
                "description": (
                    "Only files whose path starts with this, for example handbook/. "
                    "Leave blank to sync the whole bucket."
                ),
                "default": "",
            },
            "file_types": {
                "type": "array",
                "items": {"type": "string", "enum": list(MIME_TYPES)},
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
        },
        "required": ["buckets"],
        "additionalProperties": False,
    },
    source_field="buckets",
    reports_access=True,
    app_console_url="https://console.cloud.google.com/apis/credentials",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://accounts.google.com/o/oauth2/v2/auth",
        token_endpoint="https://oauth2.googleapis.com/token",
        revoke_endpoint="https://oauth2.googleapis.com/revoke",
        default_scopes=(_SCOPE,),
        required_scopes=(_SCOPE,),
        # Google hands out a refresh token only for offline access with a fresh consent.
        additional_authorization_params={"access_type": "offline", "prompt": "consent"},
    ),
)
