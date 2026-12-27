"""Amazon S3 provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.amazon_s3.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    MAX_MB,
    MIME_TYPES,
)
from app.domains.connectors.schemas.connectors import ProviderCapabilities, ProviderRegistration
from app.models.enums import ConnectorAuthType, ConnectorCapability

REGISTRATION = ProviderRegistration(
    key="amazon_s3",
    display_name="Amazon S3",
    capabilities=ProviderCapabilities(
        # An access key with its bucket, stored encrypted as ``service_account_json``.
        auth_type=ConnectorAuthType.service_account,
        capabilities=frozenset(
            {
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        max_page_size=1000,
        notes=(
            "Reads the documents of one bucket with a read-only access key. S3 does not say which "
            "people may read a file, so its documents stay closed until an administrator opens "
            "the connection."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "prefix": {
                "type": "string",
                "title": "Folder",
                "description": "Only sync this folder, for example handbook/2026. "
                "Leave blank to sync the whole bucket.",
                "maxLength": 1024,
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
        "additionalProperties": False,
    },
    reports_access=True,
    app_console_url="https://console.aws.amazon.com/iam/home#/users",
)
