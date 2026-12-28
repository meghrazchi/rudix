"""The connection's config values, checked before they decide what is read."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from app.domains.connectors.providers.intercom.registration import (
    DEFAULT_HISTORY_MONTHS,
    MAX_HISTORY_MONTHS,
    REGIONS,
)
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError


@dataclass(frozen=True)
class Settings:
    address: str
    articles: bool
    internal: bool
    conversations: bool
    history: timedelta

    @property
    def region(self) -> str:
        return REGIONS[self.address][1]


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    address = credential.get("workspace_address")
    if not isinstance(address, str) or address not in REGIONS:
        raise ConnectorPermissionError("Choose the address of your Intercom workspace")
    months = credential.get("history_months", DEFAULT_HISTORY_MONTHS)
    if type(months) is not int or not 1 <= months <= MAX_HISTORY_MONTHS:
        raise ConnectorPermissionError(
            f"The months of conversation history must be between 1 and {MAX_HISTORY_MONTHS}"
        )
    settings = Settings(
        address=address,
        articles=credential.get("include_articles") is not False,
        internal=credential.get("include_internal_articles") is not False,
        # Personal data of customers: only an explicit yes switches it on.
        conversations=credential.get("include_conversations") is True,
        history=timedelta(days=30 * months),
    )
    if not (settings.articles or settings.internal or settings.conversations):
        raise ConnectorPermissionError("Choose at least one kind of Intercom content to sync")
    return settings
