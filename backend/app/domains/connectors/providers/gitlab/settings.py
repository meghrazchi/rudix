"""The connection's settings, checked before any request is made."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError

DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 120
MAX_PROJECTS = 500
FILES, ISSUES, MERGE_REQUESTS, WIKI = KINDS = ("files", "issues", "merge_requests", "wiki")

_PROJECT_ID = re.compile(r"[1-9][0-9]{0,17}")


def project_key(value: object) -> str:
    """The number of a project; it stays the same when the project is renamed or moved."""
    text = str(value).strip()
    if _PROJECT_ID.fullmatch(text) is None:
        raise ConnectorContentError("GitLab projects must be given by their project ID")
    return text


def _flag(config: Mapping[str, Any], name: str, default: bool) -> bool:
    value = config.get(name)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text not in {"true", "false"}:
        raise ConnectorContentError(f"GitLab setting {name} must be true or false")
    return text == "true"


def _months(config: Mapping[str, Any]) -> int:
    value = config.get("history_months")
    if value is None or value == "":
        return DEFAULT_HISTORY_MONTHS
    text = str(value).strip()
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= MAX_HISTORY_MONTHS:
        raise ConnectorContentError(
            f"GitLab setting history_months must be 1 to {MAX_HISTORY_MONTHS}"
        )
    return int(text)


@dataclass(frozen=True)
class GitLabSettings:
    projects: tuple[str, ...]
    kinds: tuple[str, ...]
    include_source_code: bool
    history_months: int

    @classmethod
    def load(cls, config: Mapping[str, Any], provider_source_id: str | None) -> GitLabSettings:
        """Settings of a run; a job for one source syncs only that project."""
        if provider_source_id:
            chosen: list[object] = [provider_source_id]
        else:
            raw = config.get("projects")
            chosen = [entry for entry in raw if entry] if isinstance(raw, list | tuple) else []
        if not chosen:
            raise ConnectorContentError("No GitLab project is selected; choose at least one")
        if len(chosen) > MAX_PROJECTS:
            raise ConnectorContentError(
                f"At most {MAX_PROJECTS} GitLab projects fit in one connection"
            )
        kinds = tuple(kind for kind in KINDS if _flag(config, f"include_{kind}", True))
        if not kinds:
            raise ConnectorContentError(
                "Nothing of the GitLab projects is selected; switch on at least one kind"
            )
        return cls(
            projects=tuple(sorted({project_key(entry) for entry in chosen})),
            kinds=kinds,
            include_source_code=_flag(config, "include_source_code", False),
            history_months=_months(config),
        )

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        return hash_dict(
            [list(self.projects), list(self.kinds), self.include_source_code, self.history_months]
        )[:16]

    def history_start(self, now: datetime) -> datetime:
        return now - timedelta(days=self.history_months * 365 // 12)
