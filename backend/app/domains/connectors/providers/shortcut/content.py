"""The text of one record, read by id when it is downloaded."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.shortcut.client import (
    ShortcutClient,
    ShortcutDeniedError,
)
from app.domains.connectors.providers.shortcut.config import PATHS
from app.domains.connectors.providers.shortcut.normalizer import (
    ItemKey,
    document,
    nested,
    total,
)
from app.domains.connectors.providers.shortcut.workspace import Workspace
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

# Requests for the replies of one epic: a longer discussion does not fit into one call.
MAX_REPLY_LISTS = 100


async def read_text(client: ShortcutClient, workspace: Workspace, key: ItemKey) -> str:
    path = f"{workspace.slug}/{PATHS[key.kind]}/{key.number}"
    try:
        row = await client.entity(path)
        if "name" not in row:
            # Every record has a name: without one the beta API has changed its shape.
            raise ConnectorProviderUnavailableError("Shortcut sent a record in an unknown shape.")
        checklist: list[dict[str, Any]] = []
        comments: list[dict[str, Any]] = []
        if key.kind == "story" and total(row.get("checklist_items")):
            checklist = await client.every(f"{path}/checklist-items")
            checklist.sort(key=_position)
        if key.kind in ("story", "epic") and total(row.get("comments")):
            comments = await client.every(f"{path}/comments")
        if key.kind == "epic":
            comments = await _with_replies(client, path, comments)
    except ShortcutDeniedError as exc:
        # This one record is closed to the token; the others may not be.
        raise ConnectorContentError("Shortcut does not let the token read this.") from exc
    return document(key.kind, row, key.number, checklist=checklist, comments=comments)


def _position(task: dict[str, Any]) -> int:
    position = task.get("position")
    return position if isinstance(position, int) else 0


async def _with_replies(
    client: ShortcutClient, path: str, comments: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Every comment of an epic once, also the replies the list does not hold."""
    found = {str(comment.get("id")): comment for comment in comments}
    waiting = list(found.values())
    asked = 0
    while waiting:
        comment = waiting.pop()
        replies = comment.get("comments")
        number = str(comment.get("id"))
        if not isinstance(replies, dict) or not number.isdigit():
            continue
        known = [str(reply.get("id")) for reply in nested(replies)]
        if total(replies) <= len(known) and all(reply in found for reply in known):
            continue
        asked += 1
        if asked > MAX_REPLY_LISTS:
            raise ConnectorContentError("The Shortcut discussion is longer than Rudix reads.")
        for reply in await client.every(f"{path}/comments/{number}/comments"):
            if str(reply.get("id")) not in found:
                found[str(reply.get("id"))] = reply
                waiting.append(reply)
    return list(found.values())
