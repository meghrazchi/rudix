"""One call of a run: space after space, in slices of pages.

A space whose revision, name, and readers are the ones of the last run costs one request (its
readers). Cursors:

``{"phase": "done", "org", "spaces": {id: {"key", "ids"}}}`` between runs, and
``{"phase": "run", "org", "run", "queue", "after", "key", "old", "spaces", "gone", "before",
"read"}`` within one. No name or address of a person is kept in them.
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
    UNREADABLE,
    Audience,
    Catalog,
    is_space_gone,
    page_tree,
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


def start(catalog: Catalog, previous: Mapping[str, Any]) -> Cursor:
    """A new run. ``previous`` is what the last one kept, empty for a full pass."""
    old = dict(previous)
    return {
        "phase": "run",
        "org": catalog.organization,
        "run": uuid.uuid4().hex,
        "queue": sorted(catalog.selected | old.keys()),
        "after": "",
        "key": "",
        "old": old,
        "spaces": {},
        "gone": [],
        "before": sum(len(entry["ids"]) for entry in old.values()),
        "read": 0,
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


async def walk(
    client: GitBookClient,
    scope: Scope,
    settings: Settings,
    catalog: Catalog,
    who: Audience,
    state: Cursor,
    page_size: int,
) -> tuple[list[NormalizedExternalItem], Cursor]:
    state = {**state, "old": dict(state["old"]), "spaces": dict(state["spaces"])}
    items: list[NormalizedExternalItem] = []
    first = client.requests
    while state["queue"] and not items and client.requests - first < MAX_REQUESTS:
        space_id = state["queue"][0]
        old = state["old"].get(space_id)
        if space_id not in catalog.selected:
            if old is None:  # chosen when the run began, and not any more
                _finish(state, space_id, None)
            elif await is_space_gone(client, settings, catalog, space_id):
                state["gone"] = state["gone"] + [item_id(space_id, p) for p in old["ids"]]
                _finish(state, space_id, None)
            else:
                _finish(state, space_id, old)
            continue
        items = await _space(client, scope, catalog, who, state, space_id, page_size)
    return items, state


async def _space(
    client: GitBookClient,
    scope: Scope,
    catalog: Catalog,
    who: Audience,
    state: Cursor,
    space_id: str,
    page_size: int,
) -> list[NormalizedExternalItem]:
    space = catalog.spaces[space_id]
    old = state["old"].get(space_id)
    access = await space_access(client, space_id, who)
    title = title_of(space, "Untitled space")
    revision = space.get("revision")
    key = hash_dict(
        {
            "revision": revision,
            "title": title,
            "access": access.pages.digest(),
            "conditional": access.conditional.digest(),
        }
    )
    if old is not None and revision and old["key"] == key:
        state["read"] += 1
        _finish(state, space_id, old)
        return []
    try:
        pages = document_pages(await page_tree(client, space_id), title)
    except UNREADABLE:
        # What is stored of it stays; the next run asks again.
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
            catalog.organization,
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
    _finish(state, space_id, {"key": key, "ids": ids})
    return items


def check_something_was_read(state: Cursor, catalog: Catalog) -> None:
    if catalog.selected and not state["read"]:
        raise ConnectorPermissionError(
            "GitBook did not give the pages of any chosen space. Nothing was removed."
        )
