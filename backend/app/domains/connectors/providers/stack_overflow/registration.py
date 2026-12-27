"""Stack Overflow Internal provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

PROVIDER_KEY = "stack_overflow"
# Read the same way by Python and JavaScript. ``config.py`` checks the address closely.
ADDRESS_PATTERN = r"https://[A-Za-z0-9.\-]+(/[A-Za-z0-9_\-]+)*/?"
TOKEN_PATTERN = r"[!-~]{8,512}"

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Stack Overflow Internal",
    capabilities=ProviderCapabilities(
        # A token with the address of the team, stored as ``service_account_json``.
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
        rate_limits=(
            ProviderRateLimit(name="burst", max_requests=50, window_seconds=2),
            ProviderRateLimit(name="token_bucket_refill", max_requests=100, window_seconds=60),
        ),
        max_page_size=100,
        notes=(
            "Indexes the questions with their answers and comments, the articles, and the "
            "collections of one team. The public Stack Overflow site is not read."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "include_articles": {
                "type": "boolean",
                "default": True,
                "title": "Include articles",
                "description": "Turn off for a plan without articles.",
            },
            "include_collections": {
                "type": "boolean",
                "default": True,
                "title": "Include collections",
                "description": "Turn off for a plan without collections.",
            },
        },
        "additionalProperties": False,
    },
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="address",
                title="Team address",
                help="Copy it from your browser, for example "
                "https://stackoverflowteams.com/c/acme or https://acme.stackenterprise.co.",
                pattern=ADDRESS_PATTERN,
                max_length=300,
            ),
            SignInField(
                name="token",
                title="Access token",
                help="A personal access token without write access, or an Enterprise API "
                "access token.",
                secret=True,
                pattern=TOKEN_PATTERN,
                max_length=512,
            ),
        ),
        instruction="As an administrator, create a personal access token without write access "
        "under Account settings, and copy it with the address of your team.",
    ),
    reports_access=True,
    app_console_url="https://support.stackenterprise.co/support/solutions/articles/22000294559",
)
