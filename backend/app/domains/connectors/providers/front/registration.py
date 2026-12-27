"""Front provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "front"
KNOWLEDGE_BASE = "knowledge_base"
INBOX_ID_PATTERN = r"inb_[A-Za-z0-9]{1,40}"
MAX_SOURCES = 100
DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 120

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Front",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        # The documented limit of an OAuth partner integration, per customer company.
        rate_limits=(ProviderRateLimit(name="company", max_requests=120, window_seconds=60),),
        max_page_size=100,
        notes=(
            "Indexes published knowledge base articles. Conversations of shared inboxes are "
            "left out until an administrator chooses them. Individual inboxes are never read."
        ),
    ),
    reports_access=True,
    app_console_url="https://dev.frontapp.com/docs/create-and-manage-apps",
    source_field="sources",
    config_schema={
        "type": "object",
        "properties": {
            "sources": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^({KNOWLEDGE_BASE}|{INBOX_ID_PATTERN})$"},
                "default": [KNOWLEDGE_BASE],
                "minItems": 1,
                "maxItems": MAX_SOURCES,
                "title": "Knowledge base and shared inboxes",
                "description": (
                    "Conversations in a shared inbox contain personal data. "
                    "Only teammates with access to the inbox can find them."
                ),
            },
            "include_comments": {
                "type": "boolean",
                "default": False,
                "title": "Include internal comments on conversations",
                "description": "Comments that your team writes become part of the text.",
            },
            "internal_articles_for_all_teammates": {
                "type": "boolean",
                "default": False,
                "title": "All teammates may read internal knowledge base articles",
                "description": (
                    "Front does not say which teammate groups may read an internal knowledge "
                    "base. Switch on only if none is limited to groups; otherwise those "
                    "articles stay closed."
                ),
            },
            "external_articles_for_everyone": {
                "type": "boolean",
                "default": False,
                "title": "Everyone may read external knowledge base articles",
                "description": (
                    "Front does not say whether an external knowledge base asks its visitors to "
                    "log in. Switch on only if none does; otherwise only teammates find those "
                    "articles."
                ),
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Months of conversation history",
            },
        },
        "additionalProperties": False,
    },
    # Front has no scope parameter: resources and read permission are ticked on the app
    # (docs/connectors/front.md). It documents no address to revoke a token.
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://app.frontapp.com/oauth/authorize",
        token_endpoint="https://app.frontapp.com/oauth/token",
        token_endpoint_auth_method="client_secret_basic",
        app_permissions=(
            "knowledge_bases:read",
            "inboxes:read",
            "conversations:read",
            "messages:read",
            "comments:read",
            "teammates:read",
        ),
    ),
)
