"""Reading single items by id: their content, and whether a missing one is really gone."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.clickup import api, docs_reader
from app.domains.connectors.providers.clickup.client import (
    ClickUpClient,
    ClickUpDeniedError,
    ClickUpNotFoundError,
)
from app.domains.connectors.providers.clickup.config import ClickUpSettings, is_id
from app.domains.connectors.providers.clickup.normalizer import (
    MAX_FILE_BYTES,
    file_mime,
    page_text,
    task_text,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    Download,
    MissingItem,
)


@dataclass(frozen=True)
class ItemRef:
    kind: str
    # The task or the Doc.
    parent: str
    # The attachment or the page.
    child: str = ""


def parse_ref(provider_item_id: str) -> ItemRef | None:
    kind, _, rest = provider_item_id.partition(":")
    parts = rest.split(":")
    wanted = {"task": 1, "file": 2, "page": 2}.get(kind)
    if wanted != len(parts) or not all(is_id(part) for part in parts):
        return None
    return ItemRef(kind, *parts)


def _attachment(task: dict[str, Any], attachment_id: str) -> dict[str, Any] | None:
    for entry in task.get("attachments") or []:
        if isinstance(entry, dict) and entry.get("id") == attachment_id and file_mime(entry):
            return entry
    return None


async def read_content(
    client: ClickUpClient, settings: ClickUpSettings, ref: ItemRef
) -> tuple[bytes, str, str]:
    """The text or bytes of an item, with the readers ClickUp names now."""
    if ref.kind == "page":
        page = await docs_reader.one_page(client, settings.workspace, ref.parent, ref.child)
        return page_text(page).encode("utf-8"), "page.txt", "text/plain"
    task = await api.task(client, ref.parent)
    if api.space_of(task) not in settings.spaces:
        raise ConnectorContentError("A ClickUp task is no longer in a chosen Space.")
    known = await api.workspace_people(client, settings.workspace)
    if ref.kind == "file":
        found = _attachment(task, ref.child)
        if found is None:
            raise ConnectorContentError("A ClickUp file is no longer on its task.")
        content = await client.download(found.get("url"), max_bytes=MAX_FILE_BYTES)
        name, mime = str(found["title"]).strip(), str(file_mime(found))
    else:
        comments, note = await api.comments_or_note(client, ref.parent)
        content = task_text(task, comments, note=note).encode("utf-8")
        name, mime = "task.txt", "text/plain"
    access = await api.access_of_task(client, settings.workspace, ref.parent, known)
    return Download(content, name, mime, access)


async def find_gone(
    client: ClickUpClient, settings: ClickUpSettings, items: Sequence[MissingItem]
) -> set[str]:
    """Deleted, archived, unshared, or no longer chosen. An item whose answer cannot be used is
    left out; a source that does not answer raises and waits."""
    listed = {api.id_of(one) for one in await api.spaces(client, settings.workspace)}
    spaces = set(settings.spaces) & listed
    if not spaces:  # says nothing about single items
        raise ClickUpDeniedError("None of the chosen ClickUp Spaces can be opened.")
    check = _Check(client, settings, spaces)
    gone: set[str] = set()
    for item in items:
        ref = parse_ref(item.provider_item_id)
        try:
            if ref is not None and await check.is_gone(ref):
                gone.add(item.provider_item_id)
        except ConnectorContentError:
            continue
    return gone


class _Check:
    """The questions of one call; a task and the places of Docs are read once."""

    def __init__(self, client: ClickUpClient, settings: ClickUpSettings, spaces: set[str]) -> None:
        self._client = client
        self._settings = settings
        self._spaces = spaces
        self._places: docs_reader.Tree | None = None
        self._tasks: dict[str, dict[str, Any] | None] = {}

    async def is_gone(self, ref: ItemRef) -> bool:
        if ref.kind == "page":
            if not self._settings.include_docs:
                return True
            if self._places is None:
                self._places = await docs_reader.tree(self._client, self._spaces)
            return await _page_is_gone(self._client, self._settings.workspace, self._places, ref)
        if ref.parent not in self._tasks:
            self._tasks[ref.parent] = await _task_or_none(self._client, ref.parent)
        task = self._tasks[ref.parent]
        if task is None or task.get("archived") or api.space_of(task) not in self._spaces:
            return True
        return ref.kind == "file" and (
            not self._settings.include_attachments or _attachment(task, ref.child) is None
        )


async def _task_or_none(client: ClickUpClient, task_id: str) -> dict[str, Any] | None:
    try:
        return await api.task(client, task_id)
    except (ClickUpNotFoundError, ClickUpDeniedError):
        return None


async def _page_is_gone(
    client: ClickUpClient, workspace: str, places: docs_reader.Tree, ref: ItemRef
) -> bool:
    try:
        doc = await client.get_object(f"/v3/workspaces/{workspace}/docs/{ref.parent}")
        if not docs_reader.in_tree(doc, places):
            return True
        page = await docs_reader.one_page(client, workspace, ref.parent, ref.child)
    except (ClickUpNotFoundError, ClickUpDeniedError):
        return True
    return bool(page.get("deleted") or page.get("archived"))
