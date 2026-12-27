"""The walk over the chosen workspaces, one bounded step per call.

Aha! lists name records without their text, comments do not change a record's time, and there
is no list of deletions. So every run reads every record, and a delta compares the ids with the
ids of the run before.

The state of a walk is ``{"lists", "index", "page", "per_page", "queue", "last", "known",
"refused", "answered"}``: the lists still to read, the ids of the current list page that are not
read yet, and every record found, as ``id -> workspace``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.aha.access import as_id
from app.domains.connectors.providers.aha.client import (
    REFUSED,
    AhaClient,
    AhaNotFoundError,
    AhaTooLargeError,
)
from app.domains.connectors.providers.aha.config import Settings
from app.domains.connectors.providers.aha.records import Read, complete, fetch
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# Requests after which a step ends; one record may add up to about thirty.
STEP_REQUESTS = 20
MAX_PER_PAGE = 50
MAX_LIST_PAGES = 2000
MAX_RECORDS = 50_000

State = dict[str, Any]
# Records of a step as (kind, id, workspace of the list, what was read).
Found = list[tuple[str, str, str, Read]]


def start(settings: Settings, page_size: int) -> State:
    return {
        "lists": [[ws, kind] for ws in settings.workspaces for kind in settings.kinds],
        "index": 0,
        "page": 1,
        "per_page": max(1, min(page_size, MAX_PER_PAGE)),
        "queue": [],
        "last": [],
        "known": {},
        "refused": [],
        "answered": False,
    }


def finished(state: Mapping[str, Any]) -> bool:
    return int(state["index"]) >= len(state["lists"])


async def step(client: AhaClient, state: State, page_size: int) -> tuple[Found, State]:
    """Read until the page holds enough records or has cost enough requests."""
    state = {**state, "known": dict(state["known"]), "queue": list(state["queue"])}
    found: Found = []
    while not finished(state) and len(found) < max(1, page_size):
        if client.requests >= STEP_REQUESTS:
            break
        workspace, kind = state["lists"][state["index"]]
        if state["queue"]:
            await _read(client, state, kind, workspace, found)
        elif state["page"] is None:
            state.update(index=state["index"] + 1, page=1, last=[])
        else:
            await _list(client, state, kind, workspace)
    if finished(state) and state["lists"] and not state["answered"]:
        # Nothing at all can be read: going on would take that for an empty account.
        raise ConnectorPermissionError("Aha! refused every list of the chosen workspaces.")
    return found, state


async def _read(client: AhaClient, state: State, kind: str, workspace: str, found: Found) -> None:
    record_id = state["queue"].pop(0)
    try:
        record = await fetch(client, kind, record_id)
        said = as_id(record.get("product_id"))
        if said is not None and said != workspace:
            return  # of a workspace below; only chosen workspaces are synced
        read = await complete(client, kind, record)
    except AhaNotFoundError:
        return  # deleted since the list
    except REFUSED:
        _keep(state, f"{kind}:{record_id}", workspace)
        return
    _keep(state, f"{kind}:{record_id}", workspace)
    found.append((kind, record_id, workspace, read))


def _keep(state: State, item_id: str, workspace: str) -> None:
    state["known"][item_id] = workspace
    if len(state["known"]) > MAX_RECORDS:
        raise ConnectorProviderUnavailableError("Aha! has more records than supported.")


async def _list(client: AhaClient, state: State, kind: str, workspace: str) -> None:
    page, per_page = state["page"], state["per_page"]
    try:
        rows, more = await client.page(f"/products/{workspace}/{kind}s", f"{kind}s", page, per_page)
    except AhaTooLargeError:
        if per_page > 1:
            smaller = max(1, per_page // 5)
            # Rounded down: rows may come twice, none is passed over.
            state.update(per_page=smaller, page=(page - 1) * per_page // smaller + 1, last=[])
            return
        _refuse(state, workspace, kind)
        return
    except REFUSED:
        _refuse(state, workspace, kind)
        return
    ids = [as_id(row.get("id")) for row in rows]
    if None in ids:
        raise ConnectorProviderUnavailableError("An Aha! list row has no id.")
    if ids and ids == state["last"]:
        raise ConnectorProviderUnavailableError("Aha! repeats a page of a list.")
    if more and page >= MAX_LIST_PAGES:
        raise ConnectorProviderUnavailableError("An Aha! list has too many pages.")
    state.update(
        queue=[
            record_id
            for record_id, row in zip(ids, rows, strict=True)
            if as_id(row.get("product_id")) in (None, workspace)
        ],
        page=page + 1 if more else None,
        last=ids,
        answered=True,
    )


def _refuse(state: State, workspace: str, kind: str) -> None:
    state["refused"] = [*state["refused"], [workspace, kind]]
    state.update(index=state["index"] + 1, page=1, last=[])


async def is_gone(
    client: AhaClient, settings: Settings, item_id: str, workspace: str | None
) -> bool:
    """Deleted, outside of what is chosen now, or moved away. Unclear answers keep the record."""
    kind, _, record_id = item_id.partition(":")
    if kind not in settings.kinds or as_id(record_id) is None:
        return True
    if workspace is not None and workspace not in settings.workspaces:
        return True
    try:
        record = await fetch(client, kind, record_id)
    except AhaNotFoundError:
        return True
    except REFUSED:
        return False
    said = as_id(record.get("product_id"))
    return said is not None and said not in settings.workspaces
