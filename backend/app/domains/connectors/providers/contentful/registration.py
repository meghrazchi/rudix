"""Contentful provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.contentful.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_LINK_DEPTH,
    DEFAULT_MAX_MB,
    ENVIRONMENT_PATTERN,
    ID_PATTERN,
    MAX_LINK_DEPTH,
    MAX_MB,
    MIME_TYPES,
    REGION_PATTERN,
    SPACE_PATTERN,
    TOKEN_PATTERN,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "contentful"

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Contentful",
    capabilities=ProviderCapabilities(
        # A Delivery API key with its space, stored encrypted as ``service_account_json``.
        auth_type=ConnectorAuthType.service_account,
        capabilities=frozenset(
            {
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="calls_per_second", max_requests=55, window_seconds=1),
        ),
        max_page_size=25,
        notes=(
            "Reads the published entries of one space and environment with a read-only Delivery "
            "API key. Contentful does not say which people may read them, so they stay closed "
            "until an administrator opens them to all members."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "content_type_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{ID_PATTERN}$"},
                "title": "Content types",
                "description": "Which kinds of entries to sync.",
            },
            "open_to_all_members": {
                "type": "boolean",
                "default": False,
                "title": "All members may read this content",
                "description": "Turn on only when everyone in your organization may read "
                "everything synced here. Otherwise it stays closed.",
            },
            "locale": {
                "type": "string",
                "default": "",
                "maxLength": 35,
                "title": "Language",
                "description": "A code such as de-DE, or * for all languages. Leave blank for "
                "the default language of the space.",
            },
            "link_depth": {
                "type": "integer",
                "minimum": 0,
                "maximum": MAX_LINK_DEPTH,
                "default": DEFAULT_LINK_DEPTH,
                "title": "Depth of linked entries",
                "description": "How many levels of linked entries are written into an entry. "
                "Of content types you did not choose, only the title is written.",
            },
            "include_assets": {
                "type": "boolean",
                "default": False,
                "title": "Include files (assets)",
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
        "required": ["content_type_ids"],
        "additionalProperties": False,
    },
    source_field="content_type_ids",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="space_id",
                title="Space ID",
                help="Shown under Settings, General settings.",
                pattern=SPACE_PATTERN,
                max_length=64,
            ),
            SignInField(
                name="environment_id",
                title="Environment ID",
                help="Usually master.",
                pattern=ENVIRONMENT_PATTERN,
                max_length=64,
            ),
            SignInField(
                name="region",
                title="Data region",
                help="us, or eu for EU data residency.",
                pattern=REGION_PATTERN,
                max_length=2,
            ),
            SignInField(
                name="access_token",
                title="Content Delivery API access token",
                help="Not the Preview token and not a management token.",
                secret=True,
                pattern=TOKEN_PATTERN,
                max_length=256,
            ),
        ),
        instruction="In Contentful open Settings, API keys, add a key, give it access to the "
        "environment, and copy its Content Delivery API access token.",
    ),
    reports_access=True,
    app_console_url="https://app.contentful.com/deeplink?link=api",
)
