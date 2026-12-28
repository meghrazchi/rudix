"""Guru provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "guru"
ID_PATTERN = r"[A-Za-z0-9_\-]{1,64}"
EMAIL_PATTERN = r"[^@\s:]{1,128}@[^@\s:]{1,190}"
TOKEN_PATTERN = r"[A-Za-z0-9_\-]{8,128}"
MAX_COLLECTIONS = 100

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Guru",
    capabilities=ProviderCapabilities(
        # A user's email address with a user token, stored as ``service_account_json``.
        auth_type=ConnectorAuthType.service_account,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        max_page_size=50,
        notes=(
            "Indexes the published cards of the chosen collections with their folders, tags, "
            "and verification state. Drafts and archived cards are left out."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "collections": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{ID_PATTERN}$"},
                "title": "Collections",
                "description": "The Guru collections whose cards are synced.",
            },
            "verified_only": {
                "type": "boolean",
                "default": False,
                "title": "Only verified cards",
                "description": "Leave out cards that wait for verification.",
            },
        },
        "required": ["collections"],
        "additionalProperties": False,
    },
    source_field="collections",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="email",
                title="Guru email address",
                help="The address of the Guru user who created the token.",
                pattern=EMAIL_PATTERN,
                max_length=320,
            ),
            SignInField(
                name="user_token",
                title="User token",
                help="In Guru under Apps and integrations, API access.",
                secret=True,
                pattern=TOKEN_PATTERN,
                max_length=128,
            ),
        ),
        instruction="In Guru, sign in as a user who can open every collection to be synced, "
        "create a user token, and enter it with that user's email address.",
    ),
    reports_access=True,
    app_console_url="https://help.getguru.com/docs/gurus-api",
)
