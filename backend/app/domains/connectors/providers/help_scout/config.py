"""The keys and settings of one connection, checked before they reach a request."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.help_scout.registration import (
    DEFAULT_HISTORY_MONTHS,
    DOCS_SOURCE,
    INBOX_SOURCE_PATTERN,
    KEY_PATTERN,
    MAX_HISTORY_MONTHS,
    MAX_SOURCES,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)


@dataclass(frozen=True)
class Keys:
    docs_api_key: str
    app_id: str
    app_secret: str

    @property
    def fingerprint(self) -> str:
        """Tells remembered values of other keys apart."""
        text = f"{self.docs_api_key}\n{self.app_id}\n{self.app_secret}"
        return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True)
class Settings:
    docs: bool
    inboxes: tuple[int, ...]
    notes: bool
    history_months: int


def parse_keys(credential: Mapping[str, Any]) -> Keys:
    stored = credential.get("service_account_json")
    values = stored if isinstance(stored, Mapping) else credential
    found = []
    for name in ("docs_api_key", "app_id", "app_secret"):
        value = values.get(name)
        if not isinstance(value, str) or re.fullmatch(KEY_PATTERN, value) is None:
            raise ConnectorAuthError("The Help Scout sign-in is incomplete. Connect again.")
        found.append(value)
    return Keys(*found)


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    sources = credential.get("sources", [DOCS_SOURCE])
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_SOURCES:
        raise ConnectorPermissionError("Choose the Docs articles or at least one shared inbox.")
    inboxes: set[int] = set()
    for source in sources:
        if source == DOCS_SOURCE:
            continue
        if not isinstance(source, str) or re.fullmatch(INBOX_SOURCE_PATTERN, source) is None:
            raise ConnectorPermissionError("A chosen Help Scout inbox is not valid.")
        inboxes.add(int(source.partition(":")[2]))
    notes = credential.get("include_notes", False)
    if not isinstance(notes, bool):
        raise ConnectorPermissionError("Including internal notes must be on or off.")
    months = credential.get("history_months", DEFAULT_HISTORY_MONTHS)
    if type(months) is not int or not 1 <= months <= MAX_HISTORY_MONTHS:
        raise ConnectorPermissionError("Months of conversation history must be from 1 to 120.")
    return Settings(DOCS_SOURCE in sources, tuple(sorted(inboxes)), notes, months)
