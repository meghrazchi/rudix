"""The walk through the knowledge base of one workspace: categories, folders, articles.

Freshservice has no list of changed articles, so every run walks everything. What is still to
do is a queue in the cursor; each entry costs at most one request. The folders of one category
are read first, because a subfolder is limited by the folders above it:

- ``["categories", page, previous]``
- ``["folders", category, in_portal, page, previous]``: the folders of a category
- ``["sub", folder]``: the ids below a folder, each with its ``ancestry``
- ``["folder", folder]``: the visibility of a folder that only ``sub`` named
- ``["plan", in_portal]``: who may read each folder, then its articles
- ``["articles", folder, access, offset, size, previous]``
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.freshservice.access import Space, folder_access, within
from app.domains.connectors.providers.freshservice.client import (
    FreshserviceClient,
    FreshserviceFolderDeniedError,
    FreshserviceNotFoundError,
    FreshserviceTooLargeError,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

PUBLISHED = 2
# ``approval_status``: null when the folder needs no approval, 1 approved.
APPROVED = (None, 1)
MAX_FOLDERS = 2000
# Rows of one list.
MAX_ROWS = 50_000
# Freshservice gives at most 30 articles for a page, whatever is asked for.
ARTICLE_PAGE_SIZE = 30
_API = "/api/v2/solutions"

Entry = list[Any]
Found = list[tuple[dict[str, Any], ItemAccess]]


@dataclass
class Walk:
    """The walk as it is kept in the cursor."""

    queue: list[Entry]
    # Of the current category: id -> visibility facts, and id -> ids of the folders above.
    folders: dict[str, list[Any]]
    above: dict[str, list[int] | None]
    # Folders the key may not open, and folders whose articles were read.
    refused: int = 0
    opened: int = 0
    # A ``sub-folders`` call of this category gave no answer: nobody's place is proven.
    unproven: bool = False


def start() -> Walk:
    return Walk(queue=[["categories", 1, None]], folders={}, above={})


def is_published(article: dict[str, Any], workspace: int) -> bool:
    return (
        article.get("status") == PUBLISHED
        and article.get("approval_status") in APPROVED
        and article.get("deleted") is not True
        and in_workspace(article, workspace)
    )


def in_workspace(record: dict[str, Any], workspace: int) -> bool:
    return workspace == 0 or record.get("workspace_id") in (None, workspace)


def _facts(folder: dict[str, Any]) -> list[Any]:
    """A folder that does not name its category has no provable place: all facts unknown."""
    if type(folder.get("category_id")) is not int:
        return [None] * 4
    names = ("visibility", "department_ids", "group_ids", "requester_group_ids")
    return [folder.get(name) for name in names]


def _in_portal(category: dict[str, Any]) -> bool:
    """A category in no portal is shown to agents only. One portal accounts omit the field."""
    return category.get("visible_in_portals") != []


def _ancestors(row: dict[str, Any]) -> list[int] | None:
    parts = str(row.get("ancestry") or "").split("/")
    return [int(part) for part in parts] if all(part.isdecimal() for part in parts) else None


def _workspace_params(workspace: int) -> dict[str, str | int]:
    return {"workspace_id": workspace} if workspace else {}


async def _page(
    client: FreshserviceClient,
    path: str,
    key: str,
    page: int,
    size: int,
    previous: list[int] | None,
    params: dict[str, str | int],
) -> tuple[list[dict[str, Any]], list[int] | None]:
    """One page, and its ids when another one follows."""
    rows, more = await client.page(path, key, page, size, params)
    if not more:
        return rows, None
    ids = [row["id"] for row in rows]
    if page * size >= MAX_ROWS or ids == previous:
        raise ConnectorProviderUnavailableError("A Freshservice list does not end.")
    return rows, ids


def plan(walk: Walk, space: Space, in_portal: bool) -> dict[str, ItemAccess]:
    """Who may read each folder of the category: its own visibility and that of all above.
    When a place is not proven, a folder may lie below any other one, so all are unknown."""
    if walk.unproven:
        return dict.fromkeys(walk.folders, ItemAccess.unknown())
    return {number: _planned(walk, number, space, in_portal) for number in walk.folders}


def _planned(walk: Walk, number: str, space: Space, in_portal: bool) -> ItemAccess:
    access = folder_access(walk.folders[number], space=space, in_portal=in_portal)
    seen: set[str] = set()
    todo = [number]
    while todo:
        # Also the folders above those above, should an ancestry name only the nearest.
        above = walk.above.get(todo.pop(), [])
        if above is None:
            return ItemAccess.unknown()
        for parent in map(str, above):
            if parent in seen:
                continue
            facts = walk.folders.get(parent)
            if facts is None:
                return ItemAccess.unknown()
            access = within(access, folder_access(facts, space=space, in_portal=in_portal))
            seen.add(parent)
            todo.append(parent)
    return access


def _check_size(found: Walk | Tree) -> None:
    if len(found.folders) + len(found.above) > MAX_FOLDERS:
        raise ConnectorProviderUnavailableError("Freshservice has more folders than supported.")


async def _sub_folders(client: FreshserviceClient, number: int) -> list[dict[str, Any]]:
    return await client.whole(f"{_API}/folders/{number}/sub-folders", "sub_folders")


async def step(
    client: FreshserviceClient, walk: Walk, workspace: int, space: Space, page_size: int
) -> Found:
    """One entry of the queue; returns the published articles it showed."""
    entry, rest = walk.queue[0], walk.queue[1:]
    kind = entry[0]
    ahead: list[Entry] = []
    found: Found = []
    try:
        if kind == "categories":
            _, number, previous = entry
            rows, ids = await _page(
                client,
                f"{_API}/categories",
                "categories",
                number,
                page_size,
                previous,
                _workspace_params(workspace),
            )
            ahead = [
                ["folders", row["id"], _in_portal(row), 1, None]
                for row in rows
                if in_workspace(row, workspace) and row.get("deleted") is not True
            ]
            if ids is not None:
                ahead.append(["categories", number + 1, ids])
        elif kind == "folders":
            ahead = await _folders_step(client, walk, entry, workspace, page_size)
        elif kind == "sub":
            for row in await _sub_folders(client, entry[1]):
                walk.above[str(row["id"])] = _ancestors(row)
                if str(row["id"]) not in walk.folders:
                    ahead.append(["folder", row["id"]])
            _check_size(walk)
        elif kind == "folder":
            folder = await client.record(f"{_API}/folders/{entry[1]}", "folder")
            if folder.get("deleted") is not True and in_workspace(folder, workspace):
                walk.folders[str(entry[1])] = _facts(folder)
        elif kind == "plan":
            ahead = [
                ["articles", int(number), access.model_dump(mode="json"), 0, None, None]
                for number, access in plan(walk, space, entry[1]).items()
            ]
            walk.folders, walk.above, walk.unproven = {}, {}, False
        else:
            found, ahead = await _articles_step(client, walk, entry, workspace, page_size)
    except (FreshserviceFolderDeniedError, FreshserviceNotFoundError) as exc:
        if isinstance(exc, FreshserviceFolderDeniedError):
            walk.refused += 1
        elif kind == "categories":
            raise
        if kind == "sub":
            walk.unproven = True
        elif kind == "folders":
            # Half a category: nothing of it may carry over into the next one.
            walk.folders, walk.above, walk.unproven = {}, {}, False
    walk.queue = ahead + rest
    return found


async def _folders_step(
    client: FreshserviceClient, walk: Walk, entry: Entry, workspace: int, page_size: int
) -> list[Entry]:
    _, category, in_portal, number, previous = entry
    rows, ids = await _page(
        client,
        f"{_API}/folders",
        "folders",
        number,
        page_size,
        previous,
        {"category_id": category},
    )
    for row in rows:
        if row.get("deleted") is not True and in_workspace(row, workspace):
            walk.folders[str(row["id"])] = _facts(row)
    _check_size(walk)
    if ids is not None:
        return [["folders", category, in_portal, number + 1, ids]]
    subs: list[Entry] = [["sub", int(value)] for value in walk.folders]
    return [*subs, ["plan", in_portal]]


async def _articles_step(
    client: FreshserviceClient, walk: Walk, entry: Entry, workspace: int, page_size: int
) -> tuple[Found, list[Entry]]:
    _, folder, stored, offset, chosen, previous = entry
    sizes = _article_sizes(page_size)
    # An offset that fits no larger page any more, because the page size changed, goes on in ones.
    size = chosen or next(value for value in sizes if offset % value == 0)
    try:
        rows, ids = await _page(
            client,
            f"{_API}/articles",
            "articles",
            offset // size + 1,
            size,
            previous,
            {"folder_id": folder},
        )
    except FreshserviceNotFoundError:
        return [], []  # the folder was deleted since it was listed
    except FreshserviceTooLargeError as exc:
        walk.opened += 1
        if size > 1:
            smaller = next(value for value in sizes if value < size)
            return [], [["articles", folder, stored, offset, smaller, None]]
        # This one article cannot be read. It is left as it was, and the others go on.
        return [], [["articles", folder, stored, offset + 1, None, None]] if exc.more else []
    walk.opened += 1
    access = ItemAccess.model_validate(stored)
    found = [(row, access) for row in rows if is_published(row, workspace)]
    return found, [] if ids is None else [["articles", folder, stored, offset + size, None, ids]]


def _article_sizes(page_size: int) -> list[int]:
    """Page sizes to try, the largest first; each divides the one before."""
    full = max(1, min(page_size, ARTICLE_PAGE_SIZE))
    return sorted({full, 1, *([10] if full % 10 == 0 else [])}, reverse=True)


# -- one article, for its download -------------------------------------------------------


@dataclass
class Tree:
    """The folders of one category with what lies above each, as far as they were read.

    It is kept while it grows: a category with more folders than one minute allows requests
    would otherwise start over after every wait and never be complete.
    """

    folders: dict[str, list[Any]] = field(default_factory=dict)
    above: dict[str, list[int] | None] = field(default_factory=dict)
    page: int = 1
    previous: list[int] | None = None
    # Folders whose ``sub-folders`` were not asked for yet; None while folders are listed.
    parents: list[int] | None = None
    done: bool = False


async def _grow(client: FreshserviceClient, category: int, tree: Tree) -> None:
    """One request more."""
    if tree.parents is None:
        rows, tree.previous = await _page(
            client,
            f"{_API}/folders",
            "folders",
            tree.page,
            100,
            tree.previous,
            {"category_id": category},
        )
        tree.page += 1
        tree.folders.update({str(row["id"]): _facts(row) for row in rows})
        if tree.previous is None:
            tree.parents = [int(number) for number in tree.folders]
    elif tree.parents:
        # Without this answer no place is proven; the caller takes that as unknown.
        for row in await _sub_folders(client, tree.parents[-1]):
            tree.above[str(row["id"])] = _ancestors(row)
        tree.parents.pop()
    elif missing := next((value for value in tree.above if value not in tree.folders), None):
        try:
            tree.folders[missing] = _facts(
                await client.record(f"{_API}/folders/{missing}", "folder")
            )
        except (FreshserviceNotFoundError, FreshserviceFolderDeniedError):
            tree.folders[missing] = [None] * 4
    else:
        tree.done = True
    _check_size(tree)


async def access_now(
    client: FreshserviceClient,
    space: Space,
    article: dict[str, Any],
    memory: ScopedMemory[Tree],
    credential: dict[str, Any],
) -> ItemAccess:
    """The article's folder read now, within every folder above it."""
    number = article.get("folder_id")
    if type(number) is not int:
        return ItemAccess.unknown()
    try:
        folder = await client.record(f"{_API}/folders/{number}", "folder")
        category = folder.get("category_id")
        if type(category) is not int:
            return ItemAccess.unknown()
        shown = await client.record(f"{_API}/categories/{category}", "category")
        tree = memory.get(credential, category)
        key = str(number)
        if tree is None or (tree.done and key not in {*tree.folders, *tree.above}):
            tree = Tree()
        while not tree.done:
            await _grow(client, category, tree)
            memory.put(credential, category, tree)
    except (FreshserviceNotFoundError, FreshserviceFolderDeniedError):
        return ItemAccess.unknown()
    if key not in {*tree.folders, *tree.above}:
        return ItemAccess.unknown()  # nothing tells what lies above this folder
    one = Walk(queue=[], folders={**tree.folders, key: _facts(folder)}, above=tree.above)
    return _planned(one, key, space, _in_portal(shown))
