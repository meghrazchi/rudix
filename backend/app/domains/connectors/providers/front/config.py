"""The settings of one connection, checked before they reach a request."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.front.registration import (
    DEFAULT_HISTORY_MONTHS,
    INBOX_ID_PATTERN,
    KNOWLEDGE_BASE,
    MAX_HISTORY_MONTHS,
    MAX_SOURCES,
)
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError


@dataclass(frozen=True)
class Settings:
    knowledge_base: bool
    inboxes: tuple[str, ...]
    comments: bool
    internal_for_teammates: bool
    external_for_everyone: bool
    history_months: int


def _flag(credential: Mapping[str, Any], name: str) -> bool:
    value = credential.get(name, False)
    if not isinstance(value, bool):
        raise ConnectorPermissionError(f"The Front setting '{name}' must be on or off.")
    return value


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    sources = credential.get("sources", [KNOWLEDGE_BASE])
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_SOURCES:
        raise ConnectorPermissionError("Choose the knowledge base or at least one shared inbox.")
    inboxes: set[str] = set()
    for source in sources:
        if source == KNOWLEDGE_BASE:
            continue
        if not isinstance(source, str) or re.fullmatch(INBOX_ID_PATTERN, source) is None:
            raise ConnectorPermissionError("A chosen Front inbox is not valid.")
        inboxes.add(source)
    months = credential.get("history_months", DEFAULT_HISTORY_MONTHS)
    if type(months) is not int or not 1 <= months <= MAX_HISTORY_MONTHS:
        raise ConnectorPermissionError("Months of conversation history must be from 1 to 120.")
    return Settings(
        knowledge_base=KNOWLEDGE_BASE in sources,
        inboxes=tuple(sorted(inboxes)),
        comments=_flag(credential, "include_comments"),
        internal_for_teammates=_flag(credential, "internal_articles_for_all_teammates"),
        external_for_everyone=_flag(credential, "external_articles_for_everyone"),
        history_months=months,
    )
