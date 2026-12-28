"""The key and the settings of one connection, checked before they reach a request."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.freshdesk.registration import (
    API_KEY_PATTERN,
    DEFAULT_HISTORY_MONTHS,
    SUBDOMAIN_PATTERN,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)


@dataclass(frozen=True)
class Account:
    subdomain: str
    api_key: str = field(repr=False)

    @property
    def base_url(self) -> str:
        return f"https://{self.subdomain}.freshdesk.com"


@dataclass(frozen=True)
class Settings:
    account: Account
    include_articles: bool
    include_tickets: bool
    unsolved_tickets: bool
    private_notes: bool
    history_months: int


def parse_account(credential: Mapping[str, Any]) -> Account:
    given = credential.get("service_account_json")
    values: Mapping[str, Any] = given if isinstance(given, Mapping) else {}
    api_key = str(values.get("api_key") or "")
    if re.fullmatch(API_KEY_PATTERN, api_key) is None:
        raise ConnectorAuthError("The Freshdesk API key is missing or not valid.")
    subdomain = str(values.get("subdomain") or "")
    if re.fullmatch(SUBDOMAIN_PATTERN, subdomain) is None:
        raise ConnectorPermissionError("The Freshdesk subdomain is missing or not valid.")
    return Account(subdomain, api_key)


def _flag(credential: Mapping[str, Any], name: str, default: bool) -> bool:
    value = credential.get(name)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConnectorPermissionError(f"The Freshdesk setting '{name}' must be on or off.")
    return value


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    months = credential.get("history_months", DEFAULT_HISTORY_MONTHS)
    if not isinstance(months, int) or not 1 <= months <= 120:
        raise ConnectorPermissionError("Months of ticket history must be from 1 to 120.")
    return Settings(
        account=parse_account(credential),
        include_articles=_flag(credential, "include_articles", True),
        include_tickets=_flag(credential, "include_tickets", False),
        unsolved_tickets=_flag(credential, "include_unsolved_tickets", False),
        private_notes=_flag(credential, "include_private_notes", False),
        history_months=months,
    )
