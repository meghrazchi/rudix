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
MAX_REPOSITORIES = 500

_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}/[A-Za-z0-9._-]{1,100}")


def repository_key(value: object) -> str:
    """``owner/name`` in lower case (GitHub ignores case); an error when it is not a name."""
    name = str(value or "").strip()
    if _REPOSITORY.fullmatch(name) is None or name.split("/")[1] in {".", ".."}:
        raise ConnectorContentError("GitHub repositories must be given as owner/name")
    return name.lower()


def _flag(config: Mapping[str, Any], name: str, default: bool) -> bool:
    value = config.get(name)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text not in {"true", "false"}:
        raise ConnectorContentError(f"GitHub setting {name} must be true or false")
    return text == "true"


def _months(config: Mapping[str, Any]) -> int:
    value = config.get("history_months")
    if value is None or value == "":
        return DEFAULT_HISTORY_MONTHS
    text = str(value).strip()
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= MAX_HISTORY_MONTHS:
        raise ConnectorContentError(
            f"GitHub setting history_months must be 1 to {MAX_HISTORY_MONTHS}"
        )
    return int(text)


@dataclass(frozen=True)
class GitHubSettings:
    repositories: tuple[str, ...]
    include_issues: bool
    include_pull_requests: bool
    include_source_code: bool
    history_months: int

    @classmethod
    def load(cls, config: Mapping[str, Any], provider_source_id: str | None) -> GitHubSettings:
        """Settings of a run; a job for one source syncs only that repository."""
        if provider_source_id:
            chosen: list[object] = [provider_source_id]
        else:
            raw = config.get("repositories")
            chosen = [entry for entry in raw if entry] if isinstance(raw, list | tuple) else []
        if not chosen:
            raise ConnectorContentError("No GitHub repository is selected; choose at least one")
        if len(chosen) > MAX_REPOSITORIES:
            raise ConnectorContentError(
                f"At most {MAX_REPOSITORIES} GitHub repositories fit in one connection"
            )
        return cls(
            repositories=tuple(sorted({repository_key(entry) for entry in chosen})),
            include_issues=_flag(config, "include_issues", True),
            include_pull_requests=_flag(config, "include_pull_requests", True),
            include_source_code=_flag(config, "include_source_code", False),
            history_months=_months(config),
        )

    @property
    def includes_threads(self) -> bool:
        return self.include_issues or self.include_pull_requests

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        return hash_dict(
            [
                list(self.repositories),
                self.include_issues,
                self.include_pull_requests,
                self.include_source_code,
                self.history_months,
            ]
        )[:16]

    def history_start(self, now: datetime) -> datetime:
        return now - timedelta(days=self.history_months * 365 // 12)
