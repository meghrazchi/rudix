"""The reads that several parts of the connector share."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.clickup.access import Person, people, task_access
from app.domains.connectors.providers.clickup.client import (
    ClickUpClient,
    ClickUpDeniedError,
    ClickUpNotFoundError,
    rows,
)
from app.domains.connectors.providers.clickup.config import is_id
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

COMMENTS_PER_PAGE = 25  # fixed by ClickUp
MAX_COMMENT_PAGES = 8
MAX_THREADS = 25
MAX_ACL_PAGES = 20
# Written into the text of a task, so that its hash tells when this changes.
LATEST_ONLY = "Only the latest comments are included."
COMMENTS_UNREAD = "The comments could not be read."


def id_of(row: object) -> str:
    """The id of an entry; an entry without a usable one makes a list unusable."""
    value = row.get("id") if isinstance(row, dict) else None
    text = str(value) if type(value) in (int, str) else ""
    if not is_id(text):
        raise ConnectorProviderUnavailableError("ClickUp sent an entry without its id.")
    return text


async def workspaces(client: ClickUpClient) -> dict[str, dict[str, Any]]:
    """The Workspaces the person allowed at sign-in."""
    answer = await client.get_object("/v2/team")
    return {id_of(team): team for team in rows(answer, "teams")}


async def workspace_people(client: ClickUpClient, workspace: str) -> dict[str, Person]:
    team = (await workspaces(client)).get(workspace)
    if team is None:
        raise ClickUpDeniedError("The sign-in does not include the chosen ClickUp Workspace.")
    return people(team.get("members"))


async def spaces(client: ClickUpClient, workspace: str) -> list[dict[str, Any]]:
    answer = await client.get_object(f"/v2/team/{workspace}/space", {"archived": "false"})
    return rows(answer, "spaces")


async def task(client: ClickUpClient, task_id: str) -> dict[str, Any]:
    found = await client.get_object(f"/v2/task/{task_id}", {"include_markdown_description": "true"})
    id_of(found)
    return found


async def is_readable(client: ClickUpClient, task_id: str) -> bool:
    try:
        await task(client, task_id)
    except (ClickUpNotFoundError, ClickUpDeniedError):
        return False
    except ConnectorContentError:
        pass  # an answer that cannot be used is no proof
    return True


def space_of(entry: Mapping[str, Any]) -> str:
    space = entry.get("space")
    return str(space.get("id") or "") if isinstance(space, dict) else ""


async def access_of_task(
    client: ClickUpClient, workspace: str, task_id: str, known: Mapping[str, Person]
) -> ItemAccess:
    """Effective privacy and entries of a task; unknown, which is closed, when ClickUp
    does not tell all of it."""
    base = f"/v3/workspaces/{workspace}/task/{task_id}/acls/effective"
    try:
        data = (await client.get_object(base)).get("data")
        if not isinstance(data, dict):
            return ItemAccess.unknown()
        private = data.get("effective_private")
        # ClickUp leaves the default level out only when an object is private.
        if not isinstance(private, bool) or (
            not private and data.get("effective_default_permission_level") is None
        ):
            return ItemAccess.unknown()
        readers: list[str] = []
        cursor = ""
        for _ in range(MAX_ACL_PAGES):
            params: dict[str, str | int] = {"limit": 100}
            if cursor:
                params["cursor"] = cursor
            answer = await client.get_object(f"{base}/entries", params)
            entries = answer.get("data")
            following = answer.get("next_cursor")
            if not isinstance(entries, list) or not isinstance(following, str):
                return ItemAccess.unknown()
            for entry in entries:
                if not isinstance(entry, dict) or type(entry.get("id")) not in (int, str):
                    return ItemAccess.unknown()
                readers.append(str(entry["id"]))
            if not following:
                return task_access(workspace, private, readers, known)
            if following == cursor:
                break
            cursor = following
    except (ClickUpDeniedError, ClickUpNotFoundError, ConnectorContentError):
        return ItemAccess.unknown()
    return ItemAccess.unknown()


async def comments_of(client: ClickUpClient, task_id: str) -> tuple[list[dict[str, Any]], bool]:
    """Comments with their replies, newest first; True when older ones were left out."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    params: dict[str, str] = {}
    cut = True
    for _ in range(MAX_COMMENT_PAGES):
        batch = rows(await client.get_object(f"/v2/task/{task_id}/comment", params), "comments")
        fresh = [entry for entry in batch if id_of(entry) not in seen]
        seen.update(id_of(entry) for entry in fresh)
        found += fresh
        if len(batch) < COMMENTS_PER_PAGE:
            cut = False
            break
        if not fresh:
            raise ConnectorProviderUnavailableError("ClickUp sent the same comments again.")
        params = {"start": str(batch[-1].get("date")), "start_id": id_of(batch[-1])}
    threads = [e for e in found if str(e.get("reply_count") or "0") != "0"]
    for entry in threads[:MAX_THREADS]:
        answer = await client.get_object(f"/v2/comment/{id_of(entry)}/reply")
        found += rows(answer, "comments")
    return found, cut or len(threads) > MAX_THREADS


async def comments_or_note(client: ClickUpClient, task_id: str) -> tuple[list[dict[str, Any]], str]:
    """The comments, and what the text has to say about missing ones. Raises when the task
    itself is gone."""
    try:
        found, cut = await comments_of(client, task_id)
    except (ClickUpNotFoundError, ClickUpDeniedError, ConnectorContentError) as exc:
        if not await is_readable(client, task_id):
            raise ClickUpNotFoundError("A ClickUp task is gone.") from exc
        return [], COMMENTS_UNREAD
    return found, LATEST_ONLY if cut else ""
