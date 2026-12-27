"""Wrike provider metadata. No I/O and no adapter import."""

from __future__ import annotations

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRateLimit,
    ProviderRegistration,
)
from app.models.enums import ConnectorAuthType, ConnectorCapability

# Read-only. ``amReadOnlyGroup`` is needed for the people and subgroups of user groups.
_SCOPES = ("amReadOnlyGroup", "wsReadOnly")

REGISTRATION = ProviderRegistration(
    key="wrike",
    display_name="Wrike",
    capabilities=ProviderCapabilities(
        auth_type=ConnectorAuthType.oauth2,
        capabilities=frozenset(
            {
                ConnectorCapability.acls,
                ConnectorCapability.comments,
                ConnectorCapability.deep_links,
                ConnectorCapability.deletions,
                ConnectorCapability.delta_sync,
                ConnectorCapability.files,
                ConnectorCapability.rate_limits,
            }
        ),
        rate_limits=(ProviderRateLimit(name="requests", max_requests=400, window_seconds=60),),
        max_page_size=100,
        notes=(
            "Reads the chosen spaces, folders, and projects with their tasks, comments, and "
            "files. Readers are those Wrike shares each item with."
        ),
    ),
    source_field="locations",
    reports_access=True,
    app_console_url="https://www.wrike.com/appconsole.htm?#/api",
    config_schema={
        "type": "object",
        "properties": {
            "locations": {
                "type": "array",
                "items": {"type": "string", "pattern": "^[A-Za-z0-9_:=.-]{1,256}$"},
                "minItems": 1,
                "maxItems": 100,
                "title": "Spaces, folders and projects",
                "description": "Only what you choose is read, with everything inside it.",
            },
            "include_attachments": {
                "type": "boolean",
                "default": True,
                "title": "Files",
                "description": "Read files that were uploaded to tasks and projects.",
            },
            "trust_inherited_sharing": {
                "type": "boolean",
                "default": False,
                "title": "We do not use Selective Sharing",
                "description": (
                    "Only matters on Enterprise plans. Turn on if no folder or project of your "
                    "account limits inherited sharing."
                ),
            },
            "open_public_spaces": {
                "type": "boolean",
                "default": False,
                "title": "Public spaces are for all regular users",
                "description": "Turn on only if your account has no viewers or contributors.",
            },
        },
        "required": ["locations"],
        "additionalProperties": False,
    },
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://login.wrike.com/oauth2/authorize/v4",
        token_endpoint="https://login.wrike.com/oauth2/token",
        default_scopes=_SCOPES,
        required_scopes=_SCOPES,
        scope_separator=",",
        refresh_sends_scope=False,
        # Which data center holds the account. Checked against the official hosts.
        token_metadata_fields={"host": "host"},
    ),
)
