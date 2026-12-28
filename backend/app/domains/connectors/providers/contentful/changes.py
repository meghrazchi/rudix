"""What changed since the last run.

Removed and unpublished content comes from the sync endpoint, subscribed to deletions only.
Its changed entries are not used: it returns every language at once, cannot be limited to
content types together with deletions, and does not return an entry whose linked entry changed.
Whether something was published is told by the number and newest time of entries and assets.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.contentful.client import (
    ContentfulClient,
    ContentfulRefusedError,
    query_value,
)
from app.domains.connectors.providers.contentful.normalizer import ASSET_PREFIX, ENTRY_PREFIX
from app.domains.connectors.providers.contentful.schema import Schema, dicts, ident
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# More removals than this at once are left to a full pass, which the engine guards.
MAX_REMOVALS = 19
_MAX_PAGES = 10
_DELETED = {"DeletedEntry": ENTRY_PREFIX, "DeletedAsset": ASSET_PREFIX}


async def _follow(client: ContentfulClient, query: dict[str, str]) -> tuple[list[str], str] | None:
    """(removed ids, token for next time), or None when there is too much to read."""
    removed: dict[str, None] = {}
    for _ in range(_MAX_PAGES):
        answer = await client.get("sync", query)
        for row in dicts(answer.get("items"), "changes"):
            # The reference shows the type and id in the row itself, other resources have ``sys``.
            system = row.get("sys")
            system = system if isinstance(system, dict) else row
            kind, key = system.get("type"), system.get("id")
            if not isinstance(kind, str) or not isinstance(key, str):
                return None  # an unknown shape must not hide a removal
            if kind in _DELETED:
                removed[_DELETED[kind] + key] = None
        if len(removed) > MAX_REMOVALS:
            return None
        if token := query_value(answer.get("nextSyncUrl"), "sync_token"):
            return list(removed), token
        following = query_value(answer.get("nextPageUrl"), "sync_token")
        if not following:
            raise ConnectorProviderUnavailableError("Contentful did not say where changes end.")
        query = {"sync_token": following}
    return None


async def start_token(client: ContentfulClient) -> str:
    """A position in the list of removals; empty when this environment offers none."""
    try:
        found = await _follow(client, {"initial": "true", "type": "Deletion"})
    except (ContentfulRefusedError, ConnectorPermissionError):
        return ""
    return found[1] if found else ""


async def removals(client: ContentfulClient, token: str) -> tuple[list[str], str] | None:
    """None when the position is worthless or too much was removed: a full pass is needed."""
    try:
        return await _follow(client, {"sync_token": token})
    except (ContentfulRefusedError, ConnectorPermissionError):
        # The key itself works: the content model was just read with it.
        return None


async def still_there(client: ContentfulClient, removed: list[str]) -> set[str] | None:
    """Which of them are published here all the same, or None when that is not clear.

    The reference says that this list holds content of all environments, so a removal can belong
    to another one. An entry can also be published again."""
    found: set[str] = set()
    for path, prefix in (("entries", ENTRY_PREFIX), ("assets", ASSET_PREFIX)):
        ids = [item.removeprefix(prefix) for item in removed if item.startswith(prefix)]
        if not ids:
            continue
        query = {"sys.id[in]": ",".join(ids), "limit": str(len(ids))}
        if path == "entries":
            query["include"] = "0"
        try:
            answer = await client.get(path, query)
        except ContentfulRefusedError:
            return None
        found.update(prefix + ident(row) for row in dicts(answer.get("items"), path))
    return found


def unexplained(before: object, now: list[Any], removed: list[str]) -> bool:
    """More is gone than the removals say, as after an alias names another environment."""
    if not isinstance(before, list) or len(before) != len(now):
        return True
    return any(
        before[at] - now[at] > sum(item.startswith(prefix) for item in removed)
        for at, prefix in ((1, ENTRY_PREFIX), (3, ASSET_PREFIX))
    )


async def stamp(client: ContentfulClient, schema: Schema) -> list[Any]:
    """Differs after anything was published, unpublished, or changed in the content model."""
    found: list[Any] = [schema.digest()]
    for path in ("entries", "assets"):
        query = {"limit": "1", "order": "-sys.updatedAt"}
        if path == "entries":
            query["include"] = "0"
        answer = await client.get(path, query)
        total = answer.get("total")
        if not isinstance(total, int):
            raise ConnectorProviderUnavailableError("Contentful did not say how much there is.")
        newest = dicts(answer.get("items"), path)
        system = newest[0].get("sys") if newest else None
        found += [total, system.get("updatedAt") if isinstance(system, dict) else None]
    return found
