"""Freshdesk provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "freshdesk"
# One lowercase DNS label: the only part of the host a customer can choose.
SUBDOMAIN_PATTERN = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
API_KEY_PATTERN = r"[A-Za-z0-9_\-]{8,128}"
DEFAULT_HISTORY_MONTHS = 12

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Freshdesk",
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
        # The smallest paid plan; larger plans allow more.
        rate_limits=(
            ProviderRateLimit(name="api", max_requests=100, window_seconds=60),
            ProviderRateLimit(name="ticket_list", max_requests=40, window_seconds=60),
        ),
        max_page_size=100,
        notes=(
            "Indexes published knowledge base articles. Tickets with their conversations are "
            "off until an administrator turns them on, because they hold personal data of "
            "customers."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "include_articles": {
                "type": "boolean",
                "default": True,
                "title": "Include knowledge base articles",
            },
            "include_tickets": {
                "type": "boolean",
                "default": False,
                "title": "Include tickets and their conversations",
                "description": "Tickets hold personal data of your customers.",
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
                "description": "Notes that only your team sees become part of the ticket text.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": 120,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Months of ticket history",
            },
        },
        "additionalProperties": False,
    },
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="subdomain",
                title="Freshdesk subdomain",
                help="For acme.freshdesk.com, enter acme.",
                pattern=SUBDOMAIN_PATTERN,
                max_length=63,
            ),
            SignInField(
                name="api_key",
                title="API key",
                help="In your Freshdesk profile settings, under View API key.",
                secret=True,
                pattern=API_KEY_PATTERN,
                max_length=128,
            ),
        ),
        instruction="Sign in to Freshdesk as an administrator who can see all tickets, open "
        "your profile settings, and copy the API key.",
    ),
    reports_access=True,
    app_console_url="https://support.freshdesk.com/support/solutions/articles/215517",
)
