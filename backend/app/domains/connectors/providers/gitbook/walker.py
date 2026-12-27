"""One call of a run: space after space, in slices of pages.

A space whose revision, name, and readers are the ones of the last run costs one request (its
readers). A chosen space GitBook answers 403 or 404 for is reported at once as lost; pages that
left a space wait for the end of the run, where too many of them ask for a full pass. A space
whose page list cannot be read keeps its pages only while its readers stay the same. Cursors:

``{"phase": "done", "org", "spaces": {id: {"key", "who", "ids"}}}`` between runs, and
``{"phase": "run", "org", "run", "queue", "after", "key", "old", "spaces", "gone", "before",
"read", "unread"}`` within one. No name or address of a person is kept in them.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.gitbook.client import GitBookClient
from app.domains.connectors.providers.gitbook.config import Settings
from app.domains.connectors.providers.gitbook.normalizer import (
    Scope,
    document_pages,
    item_id,
    page_item,
    title_of,
)
from app.domains.connectors.providers.gitbook.reader import (
    LOST,
    UNREADABLE,
    Audience,
    Catalog,
    page_tree,
    probe_space,
    space_access,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
)

# Requests after which a call without a page to report hands over to the next one.
MAX_REQUESTS = 10
MAX_IDS = 50_000

Cursor = dict[str, Any]


def start(catalog: Catalog, settings: Settings, previous: Mapping[str, Any]) -> Cursor:
    """A new run. ``previous`` is what the last one kept, empty for a full pass."""
    old = dict(previous)
    if not catalog.spaces and not old and not settings.collections & catalog.parents.keys():
        raise ConnectorPermissionError(
            "None of the chosen GitBook spaces or collections can be read. Nothing was removed."
        )
    return {
        "phase": "run",
        "org": catalog.organization,
        "run": uuid.uuid4().hex,
        "queue": sorted(catalog.selected | settings.spaces | old.keys()),
        "after": "",
        "key": "",
        "old": old,
        "spaces": {},
        "gone": [],
        "before": sum(len(entry["ids"]) for entry in old.values()),
        "read": 0,
        "unread": 0,
    }


def done(state: Cursor) -> Cursor:
    return {"phase": "done", "org": state["org"], "spaces": state["spaces"]}


def _finish(state: Cursor, space_id: str, entry: Cursor | None) -> None:
    state["queue"] = state["queue"][1:]
    state["old"].pop(space_id, None)
    state.update(after="", key="")
    if entry is not None:
        state["spaces"][space_id] = entry
    if sum(len(found["ids"]) for found in state["spaces"].values()) > MAX_IDS:
        # A part of the pages would look like removed ones.
        raise ConnectorPermissionError(
            f"The chosen GitBook spaces hold more than {MAX_IDS:,} pages. "
            "Choose fewer spaces. Nothing was removed."
        )


def _lose(state: Cursor, space_id: str, lost: list[str]) -> None:
    """The stored pages of a space this token may not read any more."""
    old = state["old"].get(space_id)
    if old is not None:
        lost += [item_id(space_id, page) for page in old["ids"]]
        # Reported now, so not part of what is compared at the end.
        state["before"] -= len(old["ids"])
    # A clear answer: another space that cannot be read must not hold this back.
    state["read"] += 1
    _finish(state, space_id, None)


async def walk(
    client: GitBookClient,
    scope: Scope,
    settings: Settings,
    catalog: Catalog,
    who: Audience,
    state: Cursor,
    page_size: int,
) -> tuple[list[NormalizedExternalItem], list[str], Cursor]:
    """The items of one call, the ids of lost items, and the cursor after them."""
    state = {**state, "old": dict(state["old"]), "spaces": dict(state["spaces"])}
    items: list[NormalizedExternalItem] = []
    lost: list[str] = []
    first = client.requests
    while state["queue"] and not items and client.requests - first < MAX_REQUESTS:
        space_id = state["queue"][0]
        old = state["old"].get(space_id)
        space = catalog.spaces.get(space_id) if space_id in catalog.selected else None
        if space is None:
            verdict, space = await probe_space(client, settings, catalog, space_id)
            if verdict == "lost":
                _lose(state, space_id, lost)
                continue
            if verdict == "unchosen" and old is not None:
                state["gone"] = state["gone"] + [item_id(space_id, p) for p in old["ids"]]
            if space is None:
                _finish(state, space_id, None)
                continue
        items = await _space(
            client, scope, catalog.organization, space, who, state, page_size, lost
        )
    return items, lost, state


async def _space(
    client: GitBookClient,
    scope: Scope,
    organization: str,
    space: Mapping[str, Any],
    who: Audience,
    state: Cursor,
    page_size: int,
    lost: list[str],
) -> list[NormalizedExternalItem]:
    space_id = state["queue"][0]
    old = state["old"].get(space_id)
    access = await space_access(client, space_id, who)
    title = title_of(space, "Untitled space")
    revision = space.get("revision")
    readers = hash_dict(
        {"pages": access.pages.digest(), "conditional": access.conditional.digest()}
    )
    key = hash_dict({"revision": revision, "title": title, "readers": readers})
    if old is not None and revision and old["key"] == key:
        state["read"] += 1
        _finish(state, space_id, old)
        return []
    try:
        pages = document_pages(await page_tree(client, space_id), title)
    except LOST:
        _lose(state, space_id, lost)
        return []
    except UNREADABLE:
        # Too large or malformed: the next run asks again. The stored pages stay as long as the
        # same people may read them; new readers cannot be written without the list.
        if old is not None and old["who"] != readers:
            _lose(state, space_id, lost)
            return []
        state["unread"] += 1
        _finish(state, space_id, old)
        return []
    state["read"] += 1
    if state["key"] != key:
        state.update(after="", key=key)
    rest = [page for page in pages if page.id > state["after"]]
    shown = rest[: max(1, page_size)]
    items = [
        page_item(
            scope,
            organization,
            space,
            page,
            access.conditional if page.conditional else access.pages,
        )
        for page in shown
    ]
    if len(rest) > len(shown):
        state["after"] = shown[-1].id
        return items
    ids = [page.id for page in pages]
    if old is not None:
        kept = set(ids)
        state["gone"] = state["gone"] + [item_id(space_id, p) for p in old["ids"] if p not in kept]
    _finish(state, space_id, {"key": key, "who": readers, "ids": ids})
    return items


def check_something_was_read(state: Cursor) -> None:
    if state["unread"] and not state["read"]:
        raise ConnectorPermissionError(
            "GitBook did not give the pages of any chosen space. Nothing was removed."
        )
