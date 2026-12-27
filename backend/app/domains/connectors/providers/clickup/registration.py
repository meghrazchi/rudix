"""ClickUp provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.providers.clickup.config import MAX_SPACES, SPACE_PATTERN
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

REGISTRATION = ProviderRegistration(
    key="clickup",
    display_name="ClickUp",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.attachments,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        # The lower plans; higher ones allow more. The adapter obeys the answers.
        rate_limits=(ProviderRateLimit(name="requests", max_requests=100, window_seconds=60),),
        max_page_size=100,
        notes=(
            "Reads the tasks of the chosen Spaces with comments and files. "
            "Only people who can open a task in ClickUp find it."
        ),
    ),
    source_field="spaces",
    reports_access=True,
    app_console_url="https://developer.clickup.com/docs/authentication",
    config_schema={
        "type": "object",
        "properties": {
            "spaces": {
                "type": "array",
                "items": {"type": "string", "pattern": SPACE_PATTERN},
                "minItems": 1,
                "maxItems": MAX_SPACES,
                "title": "Spaces",
                "description": "Only the Spaces you choose are read, all from one Workspace.",
            },
            "include_attachments": {
                "type": "boolean",
                "default": True,
                "title": "Files",
                "description": "Read files that were uploaded to tasks.",
            },
            "include_docs": {
                "type": "boolean",
                "default": False,
                "title": "Docs",
                "description": (
                    "Read Docs pages. ClickUp does not tell who may open a Doc, so these pages "
                    "stay closed while Rudix enforces the access of the source."
                ),
            },
        },
        "required": ["spaces"],
        "additionalProperties": False,
    },
    # ClickUp has no scopes, no refresh tokens, and no address to give a token back to.
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://app.clickup.com/api",
        token_endpoint="https://api.clickup.com/api/v2/oauth/token",
    ),
)
