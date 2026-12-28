"""Discourse provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "discourse"
# Read the same way by Python and JavaScript. ``config.py`` checks the address closely.
ADDRESS_PATTERN = r"https://[A-Za-z0-9.\-]+(/[A-Za-z0-9_\-]+)*/?"
USERNAME_PATTERN = r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,59}"
API_KEY_PATTERN = r"[A-Za-z0-9]{32,128}"
CATEGORY_PATTERN = r"[1-9][0-9]{0,9}"
MAX_CATEGORIES = 100

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Discourse",
    capabilities=ProviderCapabilities(
        # An API key with its username and the forum address, as ``service_account_json``.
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
        rate_limits=(ProviderRateLimit(name="admin_api", max_requests=60, window_seconds=60),),
        max_page_size=100,
        notes=(
            "Indexes the topics of the chosen categories with their posts. Private messages, "
            "whispers, and hidden, deleted or unlisted content are not read."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "category_ids": {
                "type": "array",
                "items": {"type": "string", "pattern": f"^{CATEGORY_PATTERN}$"},
                "maxItems": MAX_CATEGORIES,
                "title": "Categories",
                "description": "The categories to sync. Choose subcategories separately.",
            },
        },
        "required": ["category_ids"],
        "additionalProperties": False,
    },
    source_field="category_ids",
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="address",
                title="Forum address",
                help="Copy it from your browser, for example https://forum.example.com.",
                pattern=ADDRESS_PATTERN,
                max_length=300,
            ),
            SignInField(
                name="api_username",
                title="API user",
                help="The username of the administrator the API key was made for.",
                pattern=USERNAME_PATTERN,
                max_length=60,
            ),
            SignInField(
                name="api_key",
                title="API key",
                help="A key with the scope Read-only, shown once when it is made.",
                secret=True,
                pattern=API_KEY_PATTERN,
                max_length=128,
            ),
        ),
        instruction="In the Discourse admin area, under API keys, make a key for a single "
        "administrator with the scope Read-only, and copy it with that username.",
    ),
    reports_access=True,
    app_console_url="https://meta.discourse.org/t/create-and-configure-an-api-key/230124",
)
