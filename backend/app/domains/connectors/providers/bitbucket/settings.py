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
FILES, PULL_REQUESTS = KINDS = ("files", "pull_requests")

UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_KEY = re.compile(f"{UUID}/{UUID}")
_BRACED = re.compile(rf"\{{({UUID})\}}")


def plain_uuid(value: object) -> str | None:
    """Bitbucket writes its ids in braces; None when it is not such an id."""
    found = _BRACED.fullmatch(str(value).lower())
    return found[1] if found else None


def repository_key(value: object) -> str:
    """``<workspace id>/<repository id>``; both stay the same when something is renamed."""
    text = str(value).strip().lower()
    if _KEY.fullmatch(text) is None:
        raise ConnectorContentError("Bitbucket repositories must be chosen from the list")
    return text


def _flag(config: Mapping[str, Any], name: str, default: bool) -> bool:
    value = config.get(name)
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text not in {"true", "false"}:
        raise ConnectorContentError(f"Bitbucket setting {name} must be true or false")
    return text == "true"


def _months(config: Mapping[str, Any]) -> int:
    value = config.get("history_months")
    if value is None or value == "":
        return DEFAULT_HISTORY_MONTHS
    text = str(value).strip()
    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= MAX_HISTORY_MONTHS:
        raise ConnectorContentError(
            f"Bitbucket setting history_months must be 1 to {MAX_HISTORY_MONTHS}"
        )
    return int(text)


@dataclass(frozen=True)
class BitbucketSettings:
    repositories: tuple[str, ...]
    kinds: tuple[str, ...]
    include_source_code: bool
    history_months: int

    @classmethod
    def load(cls, config: Mapping[str, Any], provider_source_id: str | None) -> BitbucketSettings:
        """Settings of a run; a job for one source syncs only that repository."""
        if provider_source_id:
            chosen: list[object] = [provider_source_id]
        else:
            raw = config.get("repositories")
            chosen = [entry for entry in raw if entry] if isinstance(raw, list | tuple) else []
        if not chosen:
            raise ConnectorContentError("No Bitbucket repository is selected; choose at least one")
        if len(chosen) > MAX_REPOSITORIES:
            raise ConnectorContentError(
                f"At most {MAX_REPOSITORIES} Bitbucket repositories fit in one connection"
            )
        repositories = tuple(sorted({repository_key(entry) for entry in chosen}))
        if len({key.partition("/")[0] for key in repositories}) > 1:
            raise ConnectorContentError(
                "The chosen Bitbucket repositories belong to several workspaces; "
                "choose repositories of one workspace and connect the others separately"
            )
        kinds = tuple(kind for kind in KINDS if _flag(config, f"include_{kind}", True))
        if not kinds:
            raise ConnectorContentError(
                "Nothing of the Bitbucket repositories is selected; switch on at least one kind"
            )
        return cls(
            repositories=repositories,
            kinds=kinds,
            include_source_code=_flag(config, "include_source_code", False),
            history_months=_months(config),
        )

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        return hash_dict(
            [
                list(self.repositories),
                list(self.kinds),
                self.include_source_code,
                self.history_months,
            ]
        )[:16]

    def history_start(self, now: datetime) -> datetime:
        return now - timedelta(days=self.history_months * 365 // 12)
