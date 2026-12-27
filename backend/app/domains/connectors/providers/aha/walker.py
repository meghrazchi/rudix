"""The walk over the chosen workspaces, one bounded step per call.

Aha! lists name records without their text, comments do not change a record's time, and there
is no list of deletions. So every run reads every record.

The state of a walk stays small however large the account is: ``{"index", "page", "per_page",
"queue", "last", "answered"}``, the list that is read now, the ids of its current page that are
not read yet, and whether any list could be read so far.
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
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

# Requests after which a step ends; one record may add up to about thirty.
STEP_REQUESTS = 20
MAX_PER_PAGE = 50
MAX_LIST_PAGES = 2000

State = dict[str, Any]
# Records of a step as (kind, id, workspace of the list, what was read).
Found = list[tuple[str, str, str, Read]]


def _first_page(page_size: int) -> State:
    """The start of any list, with full pages again after one with smaller pages."""
    return {
        "page": 1,
        "per_page": max(1, min(page_size, MAX_PER_PAGE)),
        "queue": [],
        "last": [],
    }


def start(page_size: int) -> State:
    return {"index": 0, "answered": False, **_first_page(page_size)}


def _lists(settings: Settings) -> list[tuple[str, str]]:
    return [(ws, kind) for ws in settings.workspaces for kind in settings.kinds]


def finished(settings: Settings, state: Mapping[str, Any]) -> bool:
    return int(state["index"]) >= len(_lists(settings))


async def step(
    client: AhaClient, settings: Settings, state: State, page_size: int
) -> tuple[Found, State]:
    """Read until the page holds enough records or has cost enough requests."""
    begun = state
    state = dict(state)
    found: Found = []
    while not finished(settings, state) and len(found) < max(1, page_size):
        if client.requests >= STEP_REQUESTS:
            break
        workspace, kind = _lists(settings)[state["index"]]
        try:
            if state["queue"]:
                await _read(client, state, kind, workspace, found)
            elif state["page"] is None:
                state.update(index=state["index"] + 1, **_first_page(page_size))
            elif not await _list(client, state, kind, workspace):
                # Refused. Its stored records are asked about one by one.
                state.update(index=state["index"] + 1, **_first_page(page_size))
        except ConnectorRateLimitError:
            if state == begun:
                raise
            break  # what was read counts; the next step waits
    if finished(settings, state) and not state["answered"]:
        # Nothing at all can be read: going on would take that for an empty account.
        raise ConnectorPermissionError("Aha! refused every list of the chosen workspaces.")
    return found, state


async def _read(client: AhaClient, state: State, kind: str, workspace: str, found: Found) -> None:
    record_id, *rest = state["queue"]
    try:
        record = await fetch(client, kind, record_id)
        said = as_id(record.get("product_id"))
        # Records of a workspace below are passed: only chosen workspaces are synced.
        if said is None or said == workspace:
            found.append((kind, record_id, workspace, await complete(client, kind, record)))
    except REFUSED:
        pass  # deleted since the list, or closed: ``is_gone`` decides about a stored one
    state["queue"] = rest


async def _list(client: AhaClient, state: State, kind: str, workspace: str) -> bool:
    """Take the next page of a list into the queue; False when Aha! refuses the list."""
    page, per_page = state["page"], state["per_page"]
    try:
        rows, more = await client.page(f"/products/{workspace}/{kind}s", f"{kind}s", page, per_page)
    except AhaTooLargeError:
        if per_page == 1:
            return False
        smaller = max(1, per_page // 5)
        # Rounded down: rows may come twice, none is passed over.
        state.update(per_page=smaller, page=(page - 1) * per_page // smaller + 1, last=[])
        return True
    except REFUSED:
        return False
    ids = [as_id(row.get("id")) for row in rows]
    if ids and ids == state["last"]:
        raise ConnectorProviderUnavailableError("Aha! repeats a page of a list.")
    if more and page >= MAX_LIST_PAGES:
        raise ConnectorContentError("An Aha! list has too many pages; choose fewer workspaces.")
    state.update(
        # A row without an id cannot be read, and does not stop the others.
        queue=[
            record_id
            for record_id, row in zip(ids, rows, strict=True)
            if record_id is not None and as_id(row.get("product_id")) in (None, workspace)
        ],
        page=page + 1 if more else None,
        last=ids,
        answered=True,
    )
    return True


async def is_gone(
    client: AhaClient, settings: Settings, item_id: str, workspace: str | None
) -> bool:
    """Deleted, closed to the signed-in person, moved away, or outside of what is chosen now.
    An unclear answer keeps the record."""
    kind, _, record_id = item_id.partition(":")
    if kind not in settings.kinds or as_id(record_id) is None:
        return True
    if workspace is not None and workspace not in settings.workspaces:
        return True
    try:
        record = await fetch(client, kind, record_id)
    except (AhaNotFoundError, ConnectorPermissionError):
        return True
    except ConnectorContentError:
        return False
    said = as_id(record.get("product_id"))
    return said is not None and said not in settings.workspaces
