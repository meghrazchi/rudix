"""Help Scout provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "help_scout"
DOCS_SOURCE = "docs"
INBOX_SOURCE_PATTERN = r"inbox:[0-9]{1,18}"
KEY_PATTERN = r"[A-Za-z0-9_\-]{8,128}"
MAX_SOURCES = 100
DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 120

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Help Scout",
    capabilities=ProviderCapabilities(
        # The Docs API key and the Inbox API app, stored together as ``service_account_json``.
        auth_type=ConnectorAuthType.service_account,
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
        # The Docs API with one Docs site; the Inbox API limit depends on the plan.
        rate_limits=(ProviderRateLimit(name="docs", max_requests=2000, window_seconds=600),),
        max_page_size=100,
        notes=(
            "Indexes published Docs articles. Conversations of shared inboxes are left out "
            "until an administrator chooses them."
        ),
    ),
    reports_access=True,
    app_console_url="https://developer.helpscout.com/mailbox-api/overview/authentication/",
    source_field="sources",
    config_schema={
        "type": "object",
        "properties": {
            "sources": {
                "type": "array",
                "items": {
                    "type": "string",
                    "pattern": f"^({DOCS_SOURCE}|{INBOX_SOURCE_PATTERN})$",
                },
                "default": [DOCS_SOURCE],
                "minItems": 1,
                "maxItems": MAX_SOURCES,
                "title": "Docs articles and shared inboxes",
                "description": (
                    "Conversations contain personal data. Only the users of an inbox can find them."
                ),
            },
            "include_notes": {
                "type": "boolean",
                "default": False,
                "title": "Include internal notes of conversations",
                "description": "Notes that your team writes become part of the text.",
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
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="docs_api_key",
                title="Docs API key",
                help="In Help Scout: your profile, Authentication, API Keys.",
                secret=True,
                pattern=KEY_PATTERN,
                max_length=128,
            ),
            SignInField(
                name="app_id",
                title="App ID",
                help="In Help Scout: your profile, My Apps, Create My App.",
                pattern=KEY_PATTERN,
                max_length=128,
            ),
            SignInField(
                name="app_secret",
                title="App secret",
                secret=True,
                pattern=KEY_PATTERN,
                max_length=128,
            ),
        ),
        instruction=(
            "Signed in as an Owner or Administrator, generate a Docs API key and create an app "
            "under My Apps (any redirect URL, such as https://www.google.com)."
        ),
    ),
)
