"""Web pages provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.web_pages.config import DEFAULT_MAX_PAGES, MAX_PAGES
from app.domains.connectors.schemas.connectors import ProviderCapabilities, ProviderRegistration
from app.domains.connectors.schemas.sign_in import ProviderKeySignIn, SignInField
from app.models.enums import ConnectorAuthType, ConnectorCapability

REGISTRATION = ProviderRegistration(
    key="web_pages",
    display_name="Web pages",
    capabilities=ProviderCapabilities(
        # There is no key. The address takes its place, stored as ``service_account_json``: the
        # shared base has no connection without a secret (see docs/connectors/web_pages.md).
        auth_type=ConnectorAuthType.service_account,
        capabilities=frozenset(
            {
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.rate_limits,
            }
        ),
        max_page_size=100,
        notes=(
            "Reads the pages of one public website that anyone can open without a sign-in, and "
            "follows its rules for robots. Everybody in the organization can read them."
        ),
    ),
    config_schema={
        "type": "object",
        "properties": {
            "section": {
                "type": "string",
                "title": "Section",
                "description": "Only read pages below this path, for example /docs. Leave blank "
                "to read what the address stands for.",
                "maxLength": 500,
                "default": "",
            },
            "max_pages": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_PAGES,
                "title": "Largest number of pages",
                "description": "The first pages of the sitemap are read, the rest is left out.",
                "default": DEFAULT_MAX_PAGES,
            },
        },
        "additionalProperties": False,
    },
    sign_in=ProviderKeySignIn(
        fields=(
            SignInField(
                name="address",
                title="Website address",
                help="A website such as https://www.example.com/docs, or its sitemap such as "
                "https://www.example.com/sitemap.xml. This is no password; it is only hidden "
                "while you type.",
                secret=True,
                pattern=r"\S+",
                max_length=2048,
            ),
        ),
        instruction="Enter the address of a public website. Only add websites whose content you "
        "may use. A sitemap finds the most pages.",
    ),
    reports_access=True,
    app_console_url="https://www.sitemaps.org/protocol.html",
)
