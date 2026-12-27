"""The connection's Asana settings, checked before any request is made."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError

MAX_PROJECTS = 500
_GID = re.compile(r"[0-9]{1,20}")


def is_gid(value: object) -> bool:
    return isinstance(value, str) and _GID.fullmatch(value) is not None


@dataclass(frozen=True)
class AsanaSettings:
    projects: tuple[str, ...]
    include_attachments: bool

    @classmethod
    def load(cls, config: Mapping[str, Any], provider_source_id: str | None) -> AsanaSettings:
        """Settings of a run; a job for one source syncs only that project."""
        raw = [provider_source_id] if provider_source_id else config.get("projects")
        chosen = [str(entry).strip() for entry in raw] if isinstance(raw, list | tuple) else []
        if not chosen:
            raise ConnectorContentError("No Asana project is selected; choose at least one")
        if len(chosen) > MAX_PROJECTS:
            raise ConnectorContentError(
                f"At most {MAX_PROJECTS} Asana projects fit in one connection"
            )
        if not all(is_gid(entry) for entry in chosen):
            raise ConnectorContentError("An Asana project is not valid; choose it from the list")
        attachments = config.get("include_attachments", True)
        if not isinstance(attachments, bool):
            raise ConnectorContentError("The Asana setting for files must be on or off")
        return cls(projects=tuple(sorted(set(chosen))), include_attachments=attachments)

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        return hash_dict([list(self.projects), self.include_attachments])[:16]
