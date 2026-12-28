"""Egnyte provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.egnyte.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    DOMAIN_PATTERN,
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

# Egnyte has no read-only scopes; the connector sends GET requests only.
_SCOPES = ("Egnyte.filesystem", "Egnyte.permission", "Egnyte.user", "Egnyte.group")

REGISTRATION = ProviderRegistration(
    key="egnyte",
    display_name="Egnyte",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.folders,
                ConnectorCapability.rate_limits,
            }
        ),
        # The smallest plan; larger plans allow more per day.
        rate_limits=(
            ProviderRateLimit(name="per_second", max_requests=2, window_seconds=1),
            ProviderRateLimit(name="per_day", max_requests=1000, window_seconds=86_400),
        ),
        max_page_size=200,
        notes=(
            "Indexes files of the chosen shared folders. Private folders are never listed. "
            "Egnyte allows few requests per day: a first sync takes about one request per "
            "folder and one per file."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "domain": {
                "type": "string",
                "pattern": f"^{DOMAIN_PATTERN}$",
                "title": "Egnyte domain",
                "description": "For acme.egnyte.com, enter acme.",
            },
            "folders": {
                "type": "array",
                "items": {"type": "string"},
                "title": "Folders",
                "description": "The shared folders to sync, with everything below them.",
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
        "required": ["domain", "folders"],
        "additionalProperties": False,
    },
    source_field="folders",
    reports_access=True,
    app_console_url="https://developers.egnyte.com/my-apps",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://{domain}.egnyte.com/puboauth/token",
        token_endpoint="https://{domain}.egnyte.com/puboauth/token",
        revoke_endpoint="https://{domain}.egnyte.com/pubapi/v1/tokens/revoke",
        exchange_sends=("scope",),
        refresh_sends_scope=False,
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        endpoint_params={"domain": DOMAIN_PATTERN},
    ),
)
