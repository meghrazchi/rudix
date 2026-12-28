"""Which of the items a full pass did not list are really gone. Each one is read by id."""

from __future__ import annotations

from collections.abc import Sequence

from app.domains.connectors.providers.wrike.access import ids
from app.domains.connectors.providers.wrike.client import WrikeClient, WrikeNotFoundError
from app.domains.connectors.providers.wrike.config import WrikeSettings, is_id
from app.domains.connectors.providers.wrike.reader import Scope, folder_of
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    MissingItem,
)


class GoneCheck:
    def __init__(self, client: WrikeClient, settings: WrikeSettings, scope: Scope) -> None:
        self.client = client
        self.settings = settings
        self.scope = scope
        self._parents: dict[str, bool] = {}

    def _outside(self, folders: Sequence[str]) -> bool:
        """Only when every chosen location was read is something known to be elsewhere."""
        return self.scope.complete and not any(entry in self.scope.inside for entry in folders)

    async def is_gone(self, item: MissingItem) -> bool:
        """False whenever the answer is unclear."""
        kind, _, item_id = item.provider_item_id.partition(":")
        if not is_id(item_id):
            return False
        if kind == "attachment":
            if not self.settings.include_attachments:
                return True
            return await self._attachment(item_id, item.provider_parent_id)
        if kind not in {"task", "project"}:
            return False
        return await self._parent(kind, item_id)

    async def _parent(self, kind: str, item_id: str) -> bool:
        key = f"{kind}:{item_id}"
        if key not in self._parents:
            try:
                self._parents[key] = await (
                    self._task(item_id) if kind == "task" else self._project(item_id)
                )
            except (WrikeNotFoundError, ConnectorPermissionError):
                # Deleted, or not shared with the signed-in person any more.
                self._parents[key] = True
            except ConnectorContentError:
                self._parents[key] = False
        return self._parents[key]

    async def _task(self, task_id: str) -> bool:
        task = await self.client.one(f"/tasks/{task_id}")
        if task.get("scope") != "WsTask":
            return task.get("scope") == "RbTask"
        folders = [*ids(task.get("parentIds")), *ids(task.get("superParentIds"))]
        return self._outside(folders)

    async def _project(self, folder_id: str) -> bool:
        folder = folder_of(await self.client.one(f"/folders/{folder_id}"))
        if folder is None:
            return False
        if not folder.live or folder.project is None:
            return True
        return self._outside([folder.id])

    async def _attachment(self, attachment_id: str, parent: str | None) -> bool:
        kind, _, parent_id = (parent or "").partition(":")
        try:
            if kind not in {"task", "project"} or not is_id(parent_id):
                await self.client.one(f"/attachments/{attachment_id}")
                return False
            if await self._parent(kind, parent_id):
                return True
            path = "tasks" if kind == "task" else "folders"
            listed = await self.client.entries(f"/{path}/{parent_id}/attachments")
        except (WrikeNotFoundError, ConnectorPermissionError):
            return True
        except ConnectorContentError:
            return False
        return all(entry.get("id") != attachment_id for entry in listed)
