"""The token and the settings of one connection, checked before they reach a request."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.guru.registration import (
    EMAIL_PATTERN,
    ID_PATTERN,
    MAX_COLLECTIONS,
    TOKEN_PATTERN,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)


@dataclass(frozen=True)
class Account:
    email: str = field(repr=False)
    token: str = field(repr=False)


@dataclass(frozen=True)
class Settings:
    account: Account
    collections: frozenset[str]
    verified_only: bool


def parse_account(credential: Mapping[str, Any]) -> Account:
    given = credential.get("service_account_json")
    values: Mapping[str, Any] = given if isinstance(given, Mapping) else {}
    email = str(values.get("email") or "")
    token = str(values.get("user_token") or "")
    if re.fullmatch(EMAIL_PATTERN, email) is None or re.fullmatch(TOKEN_PATTERN, token) is None:
        raise ConnectorAuthError("The Guru email address or user token is missing or not valid.")
    return Account(email, token)


def parse_settings(credential: Mapping[str, Any], source_id: str | None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    chosen = [source_id] if source_id else credential.get("collections") or []
    if not isinstance(chosen, list) or not all(
        re.fullmatch(ID_PATTERN, str(value)) for value in chosen
    ):
        raise ConnectorPermissionError("The chosen Guru collections are not valid.")
    if not 1 <= len(chosen) <= MAX_COLLECTIONS:
        raise ConnectorPermissionError(f"Choose from 1 to {MAX_COLLECTIONS} Guru collections.")
    verified_only = credential.get("verified_only", False)
    if not isinstance(verified_only, bool):
        raise ConnectorPermissionError("The setting 'Only verified cards' must be on or off.")
    return Settings(
        account=parse_account(credential),
        collections=frozenset(str(value) for value in chosen),
        verified_only=verified_only,
    )
