"""Who can read the items of a project.

A public project is readable by everybody, and Microsoft documents that denied permissions are
not enforced there. In a private project, area paths, repositories, and wikis can each be closed
to members of the project. Those lists can only be read with ``vso.security_manage``, which also
allows changing them, so this connector does not ask for it. Project and team members alone would
be too many people: the readers stay unknown, which is closed.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode


def access_mode(project: Mapping[str, Any]) -> str:
    """Only the exact word opens a project; a missing or new value does not."""
    if project.get("visibility") == "public":
        return ItemAccessMode.public_in_source.value
    return ItemAccessMode.unknown.value


def item_access(mode: str) -> ItemAccess:
    if mode == ItemAccessMode.public_in_source.value:
        return ItemAccess.public()
    return ItemAccess.unknown()
