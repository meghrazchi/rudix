"""Docs of the chosen Spaces through the v3 API. A Doc hangs on a Space, a Folder, or a List."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.providers.clickup import api
from app.domains.connectors.providers.clickup.client import ClickUpClient, rows
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

# Parent types of a Doc: Space, Folder, List. Docs of tasks and of the whole Workspace stay out.
_SPACE, _FOLDER, _LIST = 4, 5, 6
MAX_PAGE_DEPTH = 20
Tree = dict[int, set[str]]


async def tree(client: ClickUpClient, space_ids: Iterable[str]) -> Tree:
    """The ids of the Spaces and of every Folder and List in them."""
    found: Tree = {_SPACE: set(space_ids), _FOLDER: set(), _LIST: set()}
    for space_id in sorted(found[_SPACE]):
        params = {"archived": "false"}
        folders = rows(await client.get_object(f"/v2/space/{space_id}/folder", params), "folders")
        for folder in folders:
            found[_FOLDER].add(api.id_of(folder))
            for entry in folder.get("lists") or []:
                found[_LIST].add(api.id_of(entry if isinstance(entry, dict) else {"id": entry}))
        answer = await client.get_object(f"/v2/space/{space_id}/list", params)
        found[_LIST].update(api.id_of(entry) for entry in rows(answer, "lists"))
    return found


def in_tree(doc: Mapping[str, Any], places: Tree) -> bool:
    parent = doc.get("parent")
    if not isinstance(parent, dict) or doc.get("deleted") or doc.get("archived"):
        return False
    return str(parent.get("id")) in places.get(parent.get("type") or 0, set())


async def doc_list(
    client: ClickUpClient, workspace: str, cursor: str
) -> tuple[list[dict[str, Any]], str]:
    """One page of the Workspace's Docs and the cursor of the next one, empty at the end."""
    params: dict[str, str | int] = {"limit": 100}
    if cursor:
        params["cursor"] = cursor
    answer = await client.get_object(f"/v3/workspaces/{workspace}/docs", params)
    following = answer.get("next_cursor") or ""
    if not isinstance(following, str) or (following and following == cursor):
        raise ConnectorProviderUnavailableError("ClickUp sent the same list of Docs again.")
    return rows(answer, "docs"), following


async def pages_of(client: ClickUpClient, workspace: str, doc_id: str) -> list[dict[str, Any]]:
    """Every page of a Doc, nested ones too, without the deleted and archived ones."""
    answer = await client.get(
        f"/v3/workspaces/{workspace}/docs/{doc_id}/pages",
        {"max_page_depth": -1, "content_format": "text/md"},
    )
    found: list[dict[str, Any]] = []
    _collect(answer, found, 0)
    return found


def _collect(pages: object, found: list[dict[str, Any]], depth: int) -> None:
    if not isinstance(pages, list) or depth > MAX_PAGE_DEPTH:
        raise ConnectorProviderUnavailableError("ClickUp sent Doc pages of the wrong form.")
    for page in pages:
        api.id_of(page)
        if page.get("deleted") or page.get("archived"):
            continue
        found.append(page)
        _collect(page.get("pages") or [], found, depth + 1)


async def one_page(
    client: ClickUpClient, workspace: str, doc_id: str, page_id: str
) -> dict[str, Any]:
    page = await client.get_object(
        f"/v3/workspaces/{workspace}/docs/{doc_id}/pages/{page_id}",
        {"content_format": "text/md"},
    )
    api.id_of(page)
    return page
