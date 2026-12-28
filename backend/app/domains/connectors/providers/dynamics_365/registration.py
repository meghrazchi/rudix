"""Microsoft Dynamics 365 provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "dynamics_365"
# One name in front of an official Dataverse region host. ``crm9`` is the US government cloud
# that signs in with the normal Microsoft sign-in; the other sovereign clouds do not.
ENVIRONMENT_HOST = (
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"\.crm(?:[2-9]|1[124567]|19|2[0-2])?\.dynamics\.com"
)
GUID = r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}"
SECRET_PATTERN = r"[!-~]{8,512}"
CONTENT_CHOICES = ("knowledge", "case", "account", "opportunity")
DEFAULT_CONTENT = ("knowledge",)
DEFAULT_HISTORY_MONTHS = 12

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Microsoft Dynamics 365",
    capabilities=ProviderCapabilities(
        # An app registration (tenant, client, secret) with the environment it may read,
        # stored encrypted as ``service_account_json``.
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
        rate_limits=(ProviderRateLimit(name="web_api", max_requests=6000, window_seconds=300),),
        max_page_size=100,
        notes=(
            "Indexes published knowledge articles. Cases, accounts, and opportunities with "
            "their notes are off until an administrator chooses them."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "record_types": {
                "type": "array",
                "items": {"type": "string", "enum": list(CONTENT_CHOICES)},
                "minItems": 1,
                "uniqueItems": True,
                "default": list(DEFAULT_CONTENT),
                "title": "What to sync",
                "description": "Cases, accounts, and opportunities can hold personal data.",
            },
            "include_notes": {
                "type": "boolean",
                "default": True,
                "title": "Include notes on cases, accounts, and opportunities",
                "description": "A record with notes is then shown only to people who may read "
                "all notes.",
            },
            "history_months": {
                "type": "integer",
                "minimum": 0,
                "maximum": 120,
                "default": DEFAULT_HISTORY_MONTHS,
                "title": "Months of cases and opportunities",
                "description": "By last change. 0 takes all of them.",
            },
            "trust_user_emails": {
                "type": "boolean",
                "default": False,
                "title": "Trust the primary email of every user",
                "description": "Off: an email counts only when it is also the Microsoft user name.",
            },
        },
        "additionalProperties": False,
    },
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="environment",
                title="Environment address",
                help="For example acme.crm4.dynamics.com. One connection reads one environment.",
                pattern=rf"(?:https://)?{ENVIRONMENT_HOST}/?",
                max_length=120,
            ),
            SignInField(
                name="tenant_id",
                title="Directory (tenant) ID",
                help="On the overview page of the app registration.",
                pattern=GUID,
                max_length=36,
            ),
            SignInField(
                name="client_id",
                title="Application (client) ID",
                help="On the overview page of the app registration.",
                pattern=GUID,
                max_length=36,
            ),
            SignInField(
                name="client_secret",
                title="Client secret",
                help="The value of the secret, not its ID.",
                secret=True,
                pattern=SECRET_PATTERN,
                max_length=512,
            ),
        ),
        instruction="Register an app in Microsoft Entra and give it a client secret. Then add it "
        "as an application user of the environment in the Power Platform admin center, with a "
        "security role that can only read.",
    ),
    reports_access=True,
    app_console_url=(
        "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"
    ),
)
