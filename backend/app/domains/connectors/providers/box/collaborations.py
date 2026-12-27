"""Reads collaborations and group members, with a small per-run cache for folders."""

from __future__ import annotations

import time
from collections import OrderedDict
from datetime import UTC, datetime

from app.domains.connectors.providers.box.access import collaboration_reader, user_principal
from app.domains.connectors.providers.box.client import BoxClient, BoxNotFoundError
from app.domains.connectors.providers.box.config import is_box_id
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

_FIELDS = "status,role,accessible_by,expires_at"
_PAGE = 1000
_MAX_PAGES = 50
# Box refuses membership offsets above this.
_MAX_OFFSET = 10_000
_CACHE_SIZE = 2000
_CACHE_SECONDS = 600.0

Readers = list[AccessPrincipal] | None


class FolderReaderCache:
    """Folder collaborations, keyed by (organization, connection, run, folder)."""

    def __init__(self) -> None:
        self._entries: OrderedDict[tuple[str, ...], tuple[float, Readers]] = OrderedDict()

    def get(self, key: tuple[str, ...]) -> tuple[bool, Readers]:
        entry = self._entries.get(key)
        if entry is None or time.monotonic() - entry[0] > _CACHE_SECONDS:
            return False, None
        return True, entry[1]

    def put(self, key: tuple[str, ...], readers: Readers) -> None:
        self._entries[key] = (time.monotonic(), readers)
        self._entries.move_to_end(key)
        while len(self._entries) > _CACHE_SIZE:
            self._entries.popitem(last=False)


async def read_collaborators(client: BoxClient, kind: str, item_id: str) -> Readers:
    """Readers set by collaborations of one file or folder; None when unreadable."""
    readers: list[AccessPrincipal] = []
    marker = ""
    now = datetime.now(UTC)
    try:
        for _ in range(_MAX_PAGES):
            entries, following = await client.marker_page(
                f"/{kind}s/{item_id}/collaborations", fields=_FIELDS, limit=_PAGE, marker=marker
            )
            readers.extend(
                reader for entry in entries if (reader := collaboration_reader(entry, now=now))
            )
            if following is None:
                return readers
            marker = following
    except (ConnectorPermissionError, ConnectorContentError):
        return None
    return None


async def read_group(client: BoxClient, group_id: str) -> GroupMembers | None:
    """Members of a group; empty when it was deleted, None when it cannot be read fully."""
    if not is_box_id(group_id):
        return None
    members: list[AccessPrincipal] = []
    offset = 0
    try:
        while offset <= _MAX_OFFSET:
            data = await client.get(
                f"/groups/{group_id}/memberships", {"limit": _PAGE, "offset": offset}
            )
            entries = data.get("entries")
            if not isinstance(entries, list):
                raise ConnectorProviderUnavailableError("Box page has no entries")
            members.extend(
                person
                for entry in entries
                if isinstance(entry, dict) and (person := user_principal(entry.get("user")))
            )
            offset += len(entries)
            total = data.get("total_count")
            # total_count may under-report, so a full page always asks for the next one.
            if not entries or (
                len(entries) < _PAGE and not (isinstance(total, int) and total > offset)
            ):
                return GroupMembers(group_id=group_id, members=tuple(members))
    except BoxNotFoundError:
        return GroupMembers(group_id=group_id)
    except (ConnectorPermissionError, ConnectorContentError):
        return None
    return None
