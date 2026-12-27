"""Trello provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.trello.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    ID_PATTERN,
    MAX_MB,
    MIME_TYPES,
)
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "trello"

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Trello",
    capabilities=ProviderCapabilities(
        # The API key and a read token, stored encrypted as ``service_account_json``.
        auth_type=ConnectorAuthType.service_account,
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
            ProviderRateLimit(name="calls_per_token", max_requests=100, window_seconds=10),
            ProviderRateLimit(name="calls_per_key", max_requests=300, window_seconds=10),
        ),
        max_page_size=1000,
        notes=(
            "Reads the open cards of the chosen boards with their checklists, comments, and "
            "uploaded files. Only people who can open a board in Trello find its cards."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "board_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{ID_PATTERN}$"},
                "title": "Boards",
                "description": "The Trello boards to sync, all of one Workspace.",
            },
            "include_comments": {"type": "boolean", "default": True, "title": "Include comments"},
            "include_attachments": {
                "type": "boolean",
                "default": True,
                "title": "Include files attached to cards",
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
        "required": ["board_ids"],
        "additionalProperties": False,
    },
    source_field="board_ids",
    reports_access=True,
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="api_key",
                title="API key",
                help="Of your own Power-Up, under API key.",
                secret=True,
                pattern="[A-Za-z0-9]{16,64}",
                max_length=64,
            ),
            SignInField(
                name="api_token",
                title="Token",
                help="Made with scope=read for the account that opens the boards.",
                secret=True,
                pattern="[A-Za-z0-9_=\\-]{16,512}",
                max_length=512,
            ),
        ),
        instruction=(
            "Create a Power-Up and its API key. Then open "
            "https://trello.com/1/authorize?expiration=never&scope=read&response_type=token"
            "&name=Rudix&key=YOUR_API_KEY with your key in place of YOUR_API_KEY, allow "
            "access, and copy the token."
        ),
    ),
    app_console_url="https://trello.com/apps/admin",
)
