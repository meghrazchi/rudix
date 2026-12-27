"""Salesforce connector metadata: sign-in, settings, and limits."""

from __future__ import annotations

from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

# The part of the sign-in host before ".my.salesforce.com": a My Domain name, or for a
# sandbox and similar orgs the name with its fixed partition ("acme--uat.sandbox").
MY_DOMAIN_PATTERN = (
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.(?:sandbox|develop|scratch|demo|patch|trailblaze|free))?"
)
_HOST = "https://{my_domain}.my.salesforce.com/services/oauth2"

REGISTRATION = ProviderRegistration(
    key="salesforce",
    display_name="Salesforce",
    reports_access=True,
    # The setup home of the org the operator signs in to; the app manager is one search away.
    app_console_url="https://login.salesforce.com/lightning/setup/SetupOneHome/home",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.delta_sync,
                ConnectorCapability.deletions,
                ConnectorCapability.rate_limits,
            }
        ),
        # The lowest daily allowance of an Enterprise org; the real one is read per answer.
        rate_limits=(
            ProviderRateLimit(
                name="daily_api_requests", max_requests=100_000, window_seconds=86400
            ),
        ),
        max_page_size=200,
        notes=(
            "Index published knowledge articles, cases, accounts, and opportunities. Sign in "
            "with a dedicated integration user. The daily request allowance is shared with "
            "your other tools; the connector stops before the share you set."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "my_domain": {
                "type": "string",
                "pattern": f"^{MY_DOMAIN_PATTERN}$",
                "title": "Your Salesforce name",
                "description": (
                    "The part before .my.salesforce.com in your address, for example acme."
                ),
            },
            "objects": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": ["knowledge", "case", "account", "opportunity"],
                },
                "minItems": 1,
                "default": ["knowledge", "case", "account", "opportunity"],
                "title": "What to sync",
                "description": "Kinds that the signed-in user cannot read are left out.",
            },
            "extra_fields": {
                "type": "array",
                "items": {"type": "string"},
                "default": [],
                "title": "Extra fields",
                "description": "Names from Salesforce, for example Case.Root_Cause__c.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 0,
                "maximum": 120,
                "default": 12,
                "title": "History (months)",
                "description": (
                    "Cases and opportunities changed in this period are synced. 0 means all."
                ),
            },
            "api_usage_stop_percent": {
                "type": "integer",
                "minimum": 5,
                "maximum": 90,
                "default": 60,
                "title": "Pause at daily request use (%)",
                "description": (
                    "Pause when all your tools together have used this share of the daily "
                    "Salesforce requests."
                ),
            },
        },
        "required": ["my_domain"],
        "additionalProperties": False,
    },
    account_link=ProviderAccountLink(scopes=("id",)),
    oauth=ProviderOAuthConfig(
        authorization_endpoint=f"{_HOST}/authorize",
        token_endpoint=f"{_HOST}/token",
        revoke_endpoint=f"{_HOST}/revoke",
        endpoint_params={"my_domain": MY_DOMAIN_PATTERN},
        default_scopes=("api", "refresh_token"),
        required_scopes=("api",),
        optional_scopes=("refresh_token",),
        use_pkce=True,
        refresh_sends_scope=False,
        # Ask for the user name, so the admin does not sign in as themselves by accident.
        additional_authorization_params={"prompt": "login"},
        token_metadata_fields={"instance_url": "instance_url"},
        # Identity URL with the organization and user id, no name or address.
        account_id_field="id",
    ),
)
