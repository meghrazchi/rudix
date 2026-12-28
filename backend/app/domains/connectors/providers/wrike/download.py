"""The bytes of one item, with who may read it as Wrike says now."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.wrike.client import WrikeClient
from app.domains.connectors.providers.wrike.config import is_id
from app.domains.connectors.providers.wrike.documents import TaskReader
from app.domains.connectors.providers.wrike.normalizer import (
    MAX_FILE_BYTES,
    file_mime,
    project_text,
)
from app.domains.connectors.providers.wrike.reader import Scope, folder_of
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorContentError, Download


def _text(kind: str, text: str, access: ItemAccess) -> Download:
    return Download(text.encode("utf-8"), f"{kind}.txt", "text/plain", access)


async def _task(tasks: TaskReader, task_id: str) -> dict[str, Any]:
    task = await tasks.client.one(f"/tasks/{task_id}", {"descriptionFormat": "Markdown"})
    if task.get("scope") != "WsTask":
        raise ConnectorContentError("A Wrike task is in the recycle bin")
    return task


async def _project_access(client: WrikeClient, scope: Scope, folder_id: str) -> ItemAccess:
    folder = folder_of(await client.one(f"/folders/{folder_id}", {"descriptionFormat": "Markdown"}))
    if folder is None or not folder.live:
        raise ConnectorContentError("A Wrike project is in the recycle bin")
    # What Wrike says now about the project itself, with the folders above as they were read.
    scope.tree.folders[folder_id] = folder
    return scope.tree.folder_access(folder_id)


async def read_task(tasks: TaskReader, task_id: str) -> Download:
    text, access = await tasks.render(await _task(tasks, task_id))
    return _text("task", text, access)


async def read_project(client: WrikeClient, scope: Scope, folder_id: str) -> Download:
    access = await _project_access(client, scope, folder_id)
    folder = scope.tree.folders[folder_id]
    return _text("project", project_text(folder, scope.tree.directory.names), access)


async def read_attachment(tasks: TaskReader, attachment_id: str) -> Download:
    client, scope = tasks.client, tasks.scope
    attachment = await client.one(f"/attachments/{attachment_id}")
    mime = file_mime(attachment)
    if mime is None:
        raise ConnectorContentError("A Wrike file has a type or size that cannot be read")
    task_id, folder_id = attachment.get("taskId"), attachment.get("folderId")
    if is_id(task_id):
        task = await _task(tasks, str(task_id))
        access = scope.tree.task_access(task, await tasks.parents(task))
    elif is_id(folder_id):
        access = await _project_access(client, scope, str(folder_id))
    else:
        raise ConnectorContentError("Wrike did not say where a file belongs")
    content = await client.download(
        f"/attachments/{attachment_id}/download", max_bytes=MAX_FILE_BYTES
    )
    name = " ".join(str(attachment.get("name")).split())
    return Download(content, name, mime, access)
