"""The connection's ClickUp settings, checked before any request is made."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorContentError

# Placing Docs takes two calls per Space, which must fit in one minute of the lowest plan.
MAX_SPACES = 40
# A chosen Space carries its Workspace, so that one connection can be held to one Workspace.
SPACE_PATTERN = "^[0-9]{1,20}:[0-9]{1,20}$"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")


def is_id(value: object) -> bool:
    """Whether a value from ClickUp is safe to be part of an address."""
    return isinstance(value, str) and _ID.fullmatch(value) is not None


@dataclass(frozen=True)
class ClickUpSettings:
    workspace: str
    spaces: tuple[str, ...]
    include_attachments: bool
    include_docs: bool

    @classmethod
    def load(cls, config: Mapping[str, Any], provider_source_id: str | None) -> ClickUpSettings:
        """Settings of a run; a job for one source syncs only that Space."""
        raw = [provider_source_id] if provider_source_id else config.get("spaces")
        chosen = [str(entry).strip() for entry in raw] if isinstance(raw, list | tuple) else []
        if not chosen:
            raise ConnectorContentError("No ClickUp Space is selected; choose at least one.")
        if len(chosen) > MAX_SPACES:
            raise ConnectorContentError(
                f"At most {MAX_SPACES} ClickUp Spaces fit in one connection."
            )
        if not all(re.fullmatch(SPACE_PATTERN, entry) for entry in chosen):
            raise ConnectorContentError("A ClickUp Space is not valid; choose it from the list.")
        workspaces = {entry.partition(":")[0] for entry in chosen}
        if len(workspaces) > 1:
            raise ConnectorContentError(
                "Choose Spaces of one ClickUp Workspace only, and connect every other "
                "Workspace separately."
            )
        flags = {"include_attachments": True, "include_docs": False}
        for name in flags:
            value = config.get(name, flags[name])
            if not isinstance(value, bool):
                raise ConnectorContentError("A ClickUp setting must be on or off.")
            flags[name] = value
        return cls(
            workspace=workspaces.pop(),
            spaces=tuple(sorted({entry.partition(":")[2] for entry in chosen})),
            **flags,
        )

    def fingerprint(self) -> str:
        """Changes when another set of items would be synced."""
        material = [self.workspace, list(self.spaces), self.include_attachments, self.include_docs]
        return hash_dict(material)[:16]
