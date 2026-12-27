"""Freshservice provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "freshservice"
# One lowercase DNS label: the only part of the host a customer can choose.
SUBDOMAIN_PATTERN = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
API_KEY_PATTERN = r"[A-Za-z0-9_\-]{8,128}"
# "0" stands for the whole service desk of an account without workspaces.
WORKSPACE_PATTERN = r"[0-9]{1,18}"
DEFAULT_HISTORY_MONTHS = 12

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Freshservice",
    capabilities=ProviderCapabilities(
        # An API key with its account name, stored encrypted as ``service_account_json``.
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
        # The smallest plan (Starter); larger plans allow more.
        rate_limits=(
            ProviderRateLimit(name="api", max_requests=100, window_seconds=60),
            ProviderRateLimit(name="ticket_list", max_requests=40, window_seconds=60),
            ProviderRateLimit(name="people_list", max_requests=40, window_seconds=60),
        ),
        max_page_size=100,
        notes=(
            "Indexes published knowledge base articles of one workspace. Tickets with their "
            "conversations are off until an administrator turns them on, and only the "
            "assigned agent and the requester can find them."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "workspaces": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{WORKSPACE_PATTERN}$"},
                "minItems": 1,
                "maxItems": 1,
                "title": "Workspace",
                "description": "The Freshservice workspace that is read. One per connection.",
            },
            "include_articles": {
                "type": "boolean",
                "default": True,
                "title": "Include knowledge base articles",
            },
            "include_tickets": {
                "type": "boolean",
                "default": False,
                "title": "Include tickets and their conversations",
                "description": "Tickets hold personal data.",
            },
            "include_unsolved_tickets": {
                "type": "boolean",
                "default": False,
                "title": "Include tickets that are not resolved yet",
            },
            "include_private_notes": {
                "type": "boolean",
                "default": False,
                "title": "Include private notes on tickets",
                "description": "Requesters then no longer find their own tickets.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Months of ticket history",
            },
        },
        "required": ["workspaces"],
        "additionalProperties": False,
    },
    source_field="workspaces",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="subdomain",
                title="Freshservice subdomain",
                help="For acme.freshservice.com, enter acme.",
                pattern=SUBDOMAIN_PATTERN,
                max_length=63,
            ),
            SignInField(
                name="api_key",
                title="API key",
                help="In your Freshservice profile settings, next to Change password.",
                secret=True,
                pattern=API_KEY_PATTERN,
                max_length=128,
            ),
        ),
        instruction="Sign in to Freshservice as an account administrator, open your profile "
        "settings, and copy the API key.",
    ),
    reports_access=True,
    app_console_url="https://api.freshservice.com/#authentication",
)
