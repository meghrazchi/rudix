"""The connection's settings, checked before any request is made."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.linear.registration import MAX_TEAMS, TEAM_ID_PATTERN
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError


@dataclass(frozen=True)
class Settings:
    team_ids: tuple[str, ...]
    include_projects: bool
    include_documents: bool
    include_archived: bool

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        return hash_dict(
            [
                list(self.team_ids),
                self.include_projects,
                self.include_documents,
                self.include_archived,
            ]
        )[:16]


def _flag(config: Mapping[str, Any], name: str) -> bool:
    value = config.get(name)
    if value is None or value == "":
        return True
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text not in {"true", "false"}:
        raise ConnectorContentError(f"Linear setting {name} must be true or false")
    return text == "true"


def _team_id(value: object) -> str:
    text = str(value).strip().lower()
    if re.fullmatch(TEAM_ID_PATTERN, text) is None:
        raise ConnectorContentError("Linear teams must be chosen from the list")
    return text


def parse_settings(config: Mapping[str, Any], provider_source_id: str | None = None) -> Settings:
    """Settings of a run; a job for one source syncs only that team."""
    chosen: object = [provider_source_id] if provider_source_id else config.get("team_ids")
    entries = [entry for entry in chosen if entry] if isinstance(chosen, list | tuple) else []
    if not entries:
        raise ConnectorContentError("No Linear team is selected; choose at least one")
    team_ids = tuple(sorted({_team_id(entry) for entry in entries}))
    if len(team_ids) > MAX_TEAMS:
        raise ConnectorContentError(f"At most {MAX_TEAMS} Linear teams fit in one connection")
    return Settings(
        team_ids=team_ids,
        include_projects=_flag(config, "include_projects"),
        include_documents=_flag(config, "include_documents"),
        include_archived=_flag(config, "include_archived"),
    )
