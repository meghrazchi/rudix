"""One page of a pass: the items of the chosen projects, project after project, type after type.

Basecamp has no list of changes that names every edit, so each run reads everything; unchanged
items cost nothing later because their hash stays. The cursor holds only ids and addresses:

- ``queue``: the (project, type) pairs still to read;
- ``at``: the page of the first pair that is read now, ``skip``: its rows already done;
- ``opened``: whether any list could be read so far.

The provider pages by number, so an item can be missed while others are removed; the engine asks
about each missing item by id (``find_gone``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.basecamp.access import item_access
from app.domains.connectors.providers.basecamp.client import (
    API_URL,
    BasecampClient,
    is_api_address,
)
from app.domains.connectors.providers.basecamp.config import Settings
from app.domains.connectors.providers.basecamp.normalizer import (
    KINDS,
    UPLOAD,
    Kind,
    Project,
    Scope,
    document_text,
    is_live,
    record,
    wanted_file,
    wanted_kinds,
)
from app.domains.connectors.providers.basecamp.reader import (
    NONE_OPEN,
    lacks_text,
    open_projects,
    read_comments,
    read_item,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

State = dict[str, Any]
# Given an item and its text.
Remember = Callable[[NormalizedExternalItem, str], None]

# Every item with comments costs a call, and a page must end in time.
ITEMS_PER_PAGE = 20
# Lists gone through in one page at most when they hold nothing to report.
LISTS_PER_PAGE = 8
# Basecamp allows 50 calls in ten seconds. A page that needs more could never be finished.
CALLS_PER_PAGE = 25


@dataclass
class Page:
    items: list[NormalizedExternalItem]
    state: State | None


def _start(settings: Settings, projects: dict[str, Project], mode: str) -> State:
    queue = [
        [project, kind.type]
        for project in sorted(projects)
        for kind in wanted_kinds(settings)
        if kind.tool in (projects[project].tools or ())
    ]
    return {
        "mode": mode,
        "key": settings.fingerprint(),
        "queue": queue,
        "at": "",
        "skip": 0,
        "opened": not queue,
    }


async def read_page(
    client: BasecampClient,
    settings: Settings,
    scope: Scope,
    state: State,
    mode: str,
    page_size: int,
    remember: Remember,
) -> Page:
    """The next items; a cursor of another kind of run or of other choices starts again."""
    projects = await open_projects(client, settings)
    if not projects:
        # Going on would remove every item because of a lost membership.
        raise ConnectorPermissionError(NONE_OPEN)
    if state.get("mode") != mode or state.get("key") != settings.fingerprint():
        state = _start(settings, projects, mode)
    else:
        state = dict(state)
    limit = min(max(1, page_size), ITEMS_PER_PAGE)
    items: list[NormalizedExternalItem] = []
    lists = 0
    # Not counting the project list: a very long one would leave nothing for the items.
    until = client.calls + CALLS_PER_PAGE
    while state["queue"] and not items and lists < LISTS_PER_PAGE and client.calls < until:
        lists += 1
        items = await _step(client, settings, scope, state, projects, limit, until, remember)
    if state["queue"]:
        return Page(items, state)
    if not state["opened"]:
        raise ConnectorPermissionError("Basecamp does not hand out any of the chosen content.")
    return Page(items, None)


def _next_list(state: State) -> None:
    state["queue"] = state["queue"][1:]
    state["at"], state["skip"] = "", 0


async def _step(
    client: BasecampClient,
    settings: Settings,
    scope: Scope,
    state: State,
    projects: dict[str, Project],
    limit: int,
    until: int,
    remember: Remember,
) -> list[NormalizedExternalItem]:
    """The next rows of the first list, up to ``until`` calls; moves ``state`` on."""
    project_id, type_name = state["queue"][0]
    project = projects.get(project_id)
    if project is None:
        _next_list(state)
        return []
    kind = KINDS[type_name]
    account = settings.account
    url = state["at"] or (
        f"{API_URL}/{account}/projects/recordings.json"
        f"?type={kind.type}&bucket={project_id}&sort=created_at&direction=asc"
    )
    if not is_api_address(url, account):
        raise ConnectorContentError("The Basecamp cursor is not valid.")
    try:
        rows, following = await client.rows(account, url)
    except ConnectorContentError:
        # This list is refused or too large. Its stored items are asked about one by one.
        _next_list(state)
        return []
    state["opened"] = True
    done = state["skip"]
    batch = rows[done : done + limit]
    items = []
    taken = 0
    for row in batch:
        if taken and client.calls >= until:
            break
        taken += 1
        item = await _item(client, settings, scope, row, kind, project, remember)
        if item is not None:
            items.append(item)
    if done + taken < len(rows):
        state["at"], state["skip"] = url, done + taken
    elif following:
        state["at"], state["skip"] = following, 0
    else:
        _next_list(state)
    return items


async def _item(
    client: BasecampClient,
    settings: Settings,
    scope: Scope,
    row: dict[str, Any],
    kind: Kind,
    project: Project,
    remember: Remember,
) -> NormalizedExternalItem | None:
    """None for a row that is not synced or that cannot be read."""
    if not is_live(row, kind, project.id):
        return None
    account = settings.account
    try:
        if lacks_text(row, kind):
            row = await read_item(client, account, project.id, kind, str(row["id"]))
            if not is_live(row, kind, project.id):
                return None
        if kind is UPLOAD:
            wanted = wanted_file(settings, row)
            if wanted is None:
                return None
            access = item_access(account, project.id, row, ())
            return record(scope, row, kind, account, project.id, access, mime_type=wanted[1])
        comments = await read_comments(client, settings, project.id, row)
    except ConnectorContentError:
        return None
    text = document_text(row, kind, project.name, comments)
    access = item_access(account, project.id, row, comments)
    item = record(scope, row, kind, account, project.id, access, text=text)
    remember(item, text)
    return item
