"""Turns a task into its item and the items of its files."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from app.domains.connectors.providers.wrike.access import ids
from app.domains.connectors.providers.wrike.client import WrikeClient, WrikeNotFoundError
from app.domains.connectors.providers.wrike.config import WrikeSettings, is_id
from app.domains.connectors.providers.wrike.normalizer import (
    attachment_item,
    task_item,
    task_text,
)
from app.domains.connectors.providers.wrike.reader import UNREADABLE, Scope
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem

MAX_PARENT_DEPTH = 5
Items = dict[str, NormalizedExternalItem | None]


async def read_tasks(client: WrikeClient, wanted: Sequence[str]) -> list[dict[str, Any]]:
    """Tasks by id. A batch that fails is asked again one by one; unreadable ones are left out."""
    if not wanted:
        return []
    params: dict[str, str | int] = {"descriptionFormat": "Markdown"}
    try:
        return await client.entries(f"/tasks/{','.join(wanted)}", params)
    except UNREADABLE:
        found = []
        for task_id in wanted:
            try:
                found += await client.entries(f"/tasks/{task_id}", params)
            except UNREADABLE:
                continue
        return found


class TaskReader:
    def __init__(
        self,
        client: WrikeClient,
        settings: WrikeSettings,
        scope: Scope,
        organization_id: str,
        remember: Callable[[str, str, str], None],
    ) -> None:
        self.client = client
        self.settings = settings
        self.scope = scope
        self.organization_id = organization_id
        self.remember = remember
        self._parents: dict[str, dict[str, Any] | None] = {}

    async def parents(self, task: dict[str, Any]) -> list[dict[str, Any]]:
        """The tasks above a subtask: their sharing flows down to it."""
        if not self.scope.tree.inherit:
            return []
        found: list[dict[str, Any]] = []
        above = ids(task.get("superTaskIds"))
        seen: set[str] = {str(task.get("id"))}
        for _ in range(MAX_PARENT_DEPTH):
            above = tuple(entry for entry in above if entry not in seen)
            if not above:
                break
            seen.update(above)
            unknown = [entry for entry in above if entry not in self._parents]
            read = {entry.get("id"): entry for entry in await read_tasks(self.client, unknown)}
            for task_id in unknown:
                self._parents[task_id] = read.get(task_id)
            level = [parent for entry in above if (parent := self._parents[entry]) is not None]
            level = [parent for parent in level if parent.get("scope") == "WsTask"]
            found += level
            above = tuple(sorted({i for p in level for i in ids(p.get("superTaskIds"))}))
        return found

    def folders_of(self, task: dict[str, Any]) -> list[str]:
        return [*ids(task.get("parentIds")), *ids(task.get("superParentIds"))]

    def is_inside(self, task: dict[str, Any]) -> bool:
        return any(folder in self.scope.inside for folder in self.folders_of(task))

    def project_of(self, task: dict[str, Any]) -> str | None:
        projects = set(self.scope.projects())
        return next((entry for entry in self.folders_of(task) if entry in projects), None)

    async def add_by_id(self, wanted: Sequence[str], items: Items) -> None:
        """Tasks named by a new comment or file; those elsewhere in the account are passed."""
        read = await read_tasks(self.client, wanted)
        for task in read:
            # A list of one location names only its own tasks; this one does not.
            if task.get("scope") == "RbTask" or self.is_inside(task):
                await self.add(task, items)

    async def render(self, task: dict[str, Any]) -> tuple[str, ItemAccess]:
        """The text of a task with its comments, and who may read it."""
        comments = await self.client.entries(f"/tasks/{task['id']}/comments", {"plainText": "true"})
        text = task_text(task, comments, self.scope.tree.directory.names)
        return text, self.scope.tree.task_access(task, await self.parents(task))

    async def add(self, task: dict[str, Any], items: Items) -> None:
        task_id = task.get("id")
        if not is_id(task_id):
            return
        key = f"task:{task_id}"
        if task.get("scope") != "WsTask":
            if task.get("scope") == "RbTask":
                items[key] = None
            return
        try:
            text, access = await self.render(task)
            attachments = (
                await self.client.entries(f"/tasks/{task_id}/attachments")
                if self.settings.include_attachments and task.get("hasAttachments") is not False
                else []
            )
        except UNREADABLE:
            # Left out of this run; it is not taken for deleted.
            try:
                await self.client.one(f"/tasks/{task_id}")
            except WrikeNotFoundError:
                items[key] = None
            except UNREADABLE:
                pass
            return
        item = task_item(
            self.organization_id,
            self.client.host,
            task,
            text,
            self.project_of(task),
            access,
        )
        self.remember(key, item.content_hash, text)
        items[key] = item
        for attachment in attachments:
            found = attachment_item(self.organization_id, attachment, item)
            if found is not None:
                items[found.provider_item_id] = found
