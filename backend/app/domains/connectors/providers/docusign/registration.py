"""DocuSign provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "docusign"
AUTH_BASE = "https://account.docusign.com"
GUID_PATTERN = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
DEFAULT_HISTORY_MONTHS = 36
MAX_HISTORY_MONTHS = 240

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="DocuSign",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(ProviderRateLimit(name="account", max_requests=3000, window_seconds=3600),),
        max_page_size=20,
        notes=(
            "Indexes completed envelopes of the signed-in person with their documents. "
            "Readable by that person, the sender, and recipients who got it by email."
        ),
    ),
    reports_access=True,
    app_console_url="https://admindemo.docusign.com/authenticate?goTo=appsAndKeys",
    config_schema={
        "type": "object",
        "properties": {
            "history_months": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_HISTORY_MONTHS,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Months of history",
                "description": "Envelopes completed longer ago are left out.",
            },
            "account_id": {
                "type": "string",
                "pattern": f"^(?:{GUID_PATTERN})?$",
                "default": "",
                "title": "DocuSign account ID",
                "description": (
                    "Only for people with several accounts. Leave empty for the default account."
                ),
            },
        },
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint=f"{AUTH_BASE}/oauth/auth",
        token_endpoint=f"{AUTH_BASE}/oauth/token",
        token_endpoint_auth_method="client_secret_basic",
        # DocuSign has no read-only scope: "signature" is needed for every eSignature call.
        # "extended" keeps the sign-in alive for longer than 30 days.
        default_scopes=("signature", "extended"),
        required_scopes=("signature",),
        optional_scopes=("extended",),
        refresh_sends_scope=False,
    ),
)
