"""Basecamp provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.basecamp.config import (
    DEFAULT_FILE_TYPES,
    DEFAULT_MAX_MB,
    MAX_MB,
    MAX_PROJECTS,
    MIME_TYPES,
    SOURCE_PATTERN,
)
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "basecamp"


def _flag(title: str, description: str) -> dict[str, object]:
    return {"type": "boolean", "default": True, "title": title, "description": description}


REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Basecamp",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(
            ProviderRateLimit(name="calls_per_address", max_requests=50, window_seconds=10),
        ),
        max_page_size=100,
        notes=(
            "Reads messages, documents, to-dos with comments, and uploaded files of the chosen "
            "projects of one account. Pings and chats are not read. Basecamp has no read-only "
            "sign-in; Rudix only reads. Requests name the app as Rudix-Connector with a "
            "placeholder contact address, which the operator should know."
        ),
    ),
    reports_access=True,
    # Launchpad has no scopes, and Basecamp does not verify email addresses, so members
    # prove by a sign-in which person of the account they are.
    account_link=ProviderAccountLink(),
    source_field="projects",
    app_console_url="https://launchpad.37signals.com/integrations",
    config_schema={
        "type": "object",
        "properties": {
            "projects": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{SOURCE_PATTERN}$"},
                "minItems": 1,
                "maxItems": MAX_PROJECTS,
                "title": "Projects",
                "description": "The Basecamp projects to sync, all of one account.",
            },
            "include_messages": _flag("Messages", "Read the message board with its comments."),
            "include_documents": _flag("Documents", "Read documents of Docs & Files."),
            "include_todos": _flag("To-dos", "Read to-dos with their comments."),
            "include_files": _flag("Uploaded files", "Read files uploaded to Docs & Files."),
            "include_comments": _flag("Comments", "Add comments to the text of their item."),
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
        "additionalProperties": False,
    },
    # Launchpad documents no scopes and no address to give a token back.
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://launchpad.37signals.com/authorization/new",
        token_endpoint="https://launchpad.37signals.com/authorization/token",
    ),
)
