"""The connection's settings, checked before any request is made."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

# The kind of an item, and the path of its list in the API.
PATHS = {
    "story": "stories",
    "epic": "epics",
    "iteration": "iterations",
    "objective": "objectives",
    "doc": "documents",
}


@dataclass(frozen=True)
class Settings:
    include_epics: bool
    include_planning: bool
    include_archived: bool
    include_documents: bool

    def kinds(self) -> tuple[str, ...]:
        """What is synced, in the order it is listed."""
        planning = ("iteration", "objective") if self.include_planning else ()
        return (
            "story",
            *(("epic",) if self.include_epics else ()),
            *planning,
            *(("doc",) if self.include_documents else ()),
        )

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        return hash_dict([list(self.kinds()), self.include_archived])[:16]


def _flag(config: Mapping[str, Any], name: str, default: bool) -> bool:
    value = config.get(name)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text not in {"true", "false"}:
        raise ConnectorPermissionError(f"The Shortcut setting {name} must be true or false.")
    return text == "true"


def parse_settings(config: Mapping[str, Any]) -> Settings:
    return Settings(
        include_epics=_flag(config, "include_epics", True),
        include_planning=_flag(config, "include_planning", True),
        include_archived=_flag(config, "include_archived", True),
        include_documents=_flag(config, "include_documents", False),
    )
