"""The token and the settings of one connection, checked before they reach a request."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.gitbook.registration import (
    ID_PATTERN,
    MAX_SOURCES,
    SOURCE_PATTERN,
    TOKEN_PATTERN,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    organization_id: str
    spaces: frozenset[str]
    collections: frozenset[str]


def parse_token(credential: Mapping[str, Any]) -> str:
    token = str(credential.get("api_token") or "")
    if re.fullmatch(TOKEN_PATTERN, token) is None:
        raise ConnectorAuthError("The GitBook API token is missing or not valid.")
    return token


def parse_organization(credential: Mapping[str, Any]) -> str:
    value = str(credential.get("organization_id") or "").strip()
    if value and re.fullmatch(ID_PATTERN, value) is None:
        raise ConnectorPermissionError("The setting 'Organization ID' is not a GitBook ID.")
    return value


def parse_settings(credential: Mapping[str, Any], source_id: str | None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    chosen = [source_id] if source_id else credential.get("sources") or []
    if not isinstance(chosen, list) or not all(
        re.fullmatch(SOURCE_PATTERN, str(value)) for value in chosen
    ):
        raise ConnectorPermissionError("The chosen GitBook spaces or collections are not valid.")
    if not 1 <= len(chosen) <= MAX_SOURCES:
        raise ConnectorPermissionError(
            f"Choose from 1 to {MAX_SOURCES} GitBook spaces or collections."
        )
    pairs = [str(value).split(":", 1) for value in chosen]
    return Settings(
        token=parse_token(credential),
        organization_id=parse_organization(credential),
        spaces=frozenset(found for kind, found in pairs if kind == "space"),
        collections=frozenset(found for kind, found in pairs if kind == "collection"),
    )
