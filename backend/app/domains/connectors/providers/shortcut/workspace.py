"""Which workspace a token reads, and the people of that workspace.

A Shortcut token belongs to one workspace. Stories, epics, iterations, and objectives cannot be
made private there, so their readers are the active people of the workspace, as one group.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.shortcut.client import (
    ShortcutClient,
    ShortcutDeniedError,
    ShortcutRefusedError,
)
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderUnavailableError,
)

_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}"
# Every role that sees the whole workspace; another one is not guessed to.
_ROLES = frozenset({"owner", "admin", "member", "observer"})
_GROUP = "members:"


@dataclass(frozen=True)
class Workspace:
    id: str
    slug: str

    def access(self) -> ItemAccess:
        return ItemAccess.restricted([AccessPrincipal.group(f"{_GROUP}{self.id}")])


Memory = ScopedMemory[Workspace]


def uuid_of(value: object) -> str | None:
    text = str(value or "").lower()
    return text if re.fullmatch(_UUID, text) else None


async def read_workspace(
    client: ShortcutClient, memory: Memory, credential: dict[str, Any]
) -> Workspace:
    """The workspace of the token, which must be able to read and nothing else."""
    token = str(credential.get("api_token") or credential.get("access_token") or "")
    key = hashlib.sha256(token.encode()).hexdigest()
    if (known := memory.get(credential, key)) is not None:
        return known
    who = await client.entity("whoami")
    authorization = who.get("authorization")
    scopes = authorization.get("scopes") if isinstance(authorization, dict) else None
    if not isinstance(scopes, list) or not scopes or any(scope != "read" for scope in scopes):
        raise ConnectorAuthError(
            "This Shortcut token is not read-only. Create a token with read-only access."
        )
    workspace = who.get("workspace")
    workspace = workspace if isinstance(workspace, dict) else {}
    found, slug = uuid_of(workspace.get("id")), str(workspace.get("slug") or "")
    if found is None or not re.fullmatch(_SLUG, slug):
        raise ConnectorProviderUnavailableError("Shortcut did not name the workspace of the token.")
    result = Workspace(found, slug)
    memory.put(credential, key, result)
    return result


def _person(row: dict[str, Any]) -> AccessPrincipal | None:
    """An active human; a field that is missing gives nothing."""
    found = uuid_of(row.get("id"))
    if found is None or row.get("disabled") is not False or row.get("agent"):
        return None
    if str(row.get("role") or "").lower() not in _ROLES:
        return None
    email = row.get("email_address")
    valid = isinstance(email, str) and "@" in email and len(email) <= 320
    return AccessPrincipal.user(found, email if valid else None)


async def read_members(
    client: ShortcutClient, workspace: Workspace, group_ids: Sequence[str]
) -> list[GroupMembers]:
    result = []
    for group_id in group_ids:
        if group_id != f"{_GROUP}{workspace.id}":
            # The token reads another workspace now: nobody keeps access through the old one.
            result.append(GroupMembers(group_id=group_id, members=()))
            continue
        try:
            rows = await client.every(f"{workspace.slug}/members", {"filter": "exclude_disabled"})
        except (ShortcutDeniedError, ShortcutRefusedError):
            continue
        people = tuple(person for row in rows if (person := _person(row)) is not None)
        # The owner of the token is a person, so a list without any was not read.
        if people:
            result.append(GroupMembers(group_id=group_id, members=people))
    return result
