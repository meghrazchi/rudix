"""One page of a sync: first every chosen project, then the tasks of each.

The cursor is plain JSON. Between runs it holds the time of the last run and the access mode
of each project then; during a run also ``run``, the exact place to go on. All modes are read
before the first task, because a task can be in several projects.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.asana import documents
from app.domains.connectors.providers.asana.access import GONE, access_through, project_mode
from app.domains.connectors.providers.asana.client import (
    AsanaClient,
    AsanaNotFoundError,
    AsanaStatusError,
    Page,
    Params,
    gid_of,
)
from app.domains.connectors.providers.asana.config import AsanaSettings
from app.domains.connectors.providers.asana.normalizer import (
    attachment_item,
    parse_time,
    project_item,
    project_text,
    task_item,
    task_projects,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import ConnectorContentError

# Repeated at the start of a delta: clocks differ, and lists lag behind writes.
OVERLAP = timedelta(minutes=10)
# Every project or task costs two more calls, and a page has to end in time.
MAX_PER_PAGE = 20
# How often a task list may start over because its position ran out.
MAX_RESTARTS = 3


class FullPassNeeded(Exception):
    """Changes alone cannot show everything that was removed; all has to be read again."""


@dataclass
class Changes:
    """Changed items by id; None marks a removed one."""

    items: list[tuple[str, NormalizedExternalItem | None]] = field(default_factory=list)
    cursor: dict[str, Any] = field(default_factory=dict)
    finished: bool = False


def is_between_runs(cursor: Mapping[str, Any]) -> bool:
    return "since" in cursor and "run" not in cursor


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Walker:
    def __init__(
        self,
        client: AsanaClient,
        settings: AsanaSettings,
        *,
        organization_id: str,
        page_size: int,
        now: datetime,
        remember: Callable[[str, str], None],
    ) -> None:
        self.client = client
        self.settings = settings
        self.organization_id = organization_id
        self.page_size = max(1, min(page_size, MAX_PER_PAGE))
        self.now = now
        self.remember = remember

    async def next_page(self, cursor: Mapping[str, Any]) -> Changes:
        """Work off one page; an empty cursor starts from the beginning."""
        fingerprint = self.settings.fingerprint()
        if cursor and cursor.get("config") != fingerprint:
            raise FullPassNeeded
        known: dict[str, str] = dict(cursor.get("modes") or {})
        since: str | None = cursor.get("since")
        run: dict[str, Any] = dict(
            cursor.get("run")
            or {"started": _iso(self.now), "phase": "projects", "index": 0, "modes": {}}
        )
        page = Changes()
        if run["phase"] == "projects":
            run = await self._projects_page(run, known, page)
        else:
            run = await self._tasks_page(run, known, since, page)
        page.cursor = {"config": fingerprint}
        page.finished = run["phase"] == "tasks" and run["index"] == len(self.settings.projects)
        if page.finished:
            page.cursor.update(since=run["started"], modes=run["modes"])
        else:
            page.cursor["run"] = run
            if since is not None:
                page.cursor.update(since=since, modes=known)
        return page

    async def _projects_page(
        self, run: dict[str, Any], known: dict[str, str], page: Changes
    ) -> dict[str, Any]:
        end = run["index"] + self.page_size
        modes = dict(run["modes"])
        run = dict(run)
        for gid in self.settings.projects[run["index"] : end]:
            modes[gid] = await self._project(gid, run, page)
            if modes[gid] == GONE and known.get(gid, GONE) != GONE:
                raise FullPassNeeded  # its tasks are in no list any more
        if end < len(self.settings.projects):
            return {**run, "index": end, "modes": modes}
        return {**run, "phase": "tasks", "index": self._following(-1, modes), "modes": modes}

    def _following(self, index: int, modes: Mapping[str, str]) -> int:
        """The next project that still exists, or the end."""
        projects = self.settings.projects
        return next(
            (n for n in range(index + 1, len(projects)) if modes[projects[n]] != GONE),
            len(projects),
        )

    async def _project(self, gid: str, run: dict[str, Any], page: Changes) -> str:
        """Add the project with its files; returns its access mode."""
        try:
            project = await documents.get_project(self.client, gid)
        except AsanaNotFoundError:
            return GONE
        workspace = gid_of(project.get("workspace"))
        if run.setdefault("workspace", workspace) != workspace:
            raise ConnectorContentError(
                "The chosen Asana projects belong to different workspaces. "
                "Choose projects of one workspace, and connect the others separately."
            )
        mode = project_mode(project)
        text = project_text(project)
        access = access_through([gid], {gid: mode})
        item = project_item(self.organization_id, project, text, access)
        self._add(item, text, page)
        if self.settings.include_attachments:
            self._add_files(await documents.list_attachments(self.client, gid), item, page)
        return mode

    def _add(self, item: NormalizedExternalItem, text: str, page: Changes) -> None:
        self.remember(item.provider_item_id, text)
        page.items.append((item.provider_item_id, item))

    def _add_files(
        self, attachments: list[dict[str, Any]], parent: NormalizedExternalItem, page: Changes
    ) -> None:
        for attachment in attachments:
            item = attachment_item(self.organization_id, attachment, parent)
            if item is not None:
                page.items.append((item.provider_item_id, item))

    async def _tasks_page(
        self, run: dict[str, Any], known: dict[str, str], since: str | None, page: Changes
    ) -> dict[str, Any]:
        gid = self.settings.projects[run["index"]]
        params: Params = {"project": gid}
        # A changed access mode concerns every task, so all of them are sent again.
        if since is not None and known.get(gid) == run["modes"][gid]:
            params["modified_since"] = _iso(parse_time(since) - OVERLAP)
        listing = await self._list(params, run.get("offset"))
        place = {key: value for key, value in run.items() if key not in {"offset", "restarts"}}
        if listing is None:
            restarts = run.get("restarts", 0) + 1
            if restarts > MAX_RESTARTS:
                raise ConnectorContentError("Asana lost the place in a task list too often")
            return {**place, "restarts": restarts}
        for task in listing.entries:
            # Old section headings were tasks.
            if task.get("resource_subtype") != "section":
                await self._task(task, gid, run["modes"], page)
        if listing.offset is not None:
            following = {**place, "offset": listing.offset}
            if "restarts" in run:
                following["restarts"] = run["restarts"]
            return following
        return {**place, "index": self._following(run["index"], run["modes"])}

    async def _list(self, params: Params, offset: str | None) -> Page | None:
        """A page of tasks; None when Asana does not know the position any more."""
        try:
            return await self.client.get_page(
                "/tasks",
                params,
                fields=documents.TASK_FIELDS,
                limit=self.page_size,
                offset=offset,
            )
        except AsanaStatusError as exc:
            if exc.status == 400 and offset is not None:
                return None
            raise

    async def _task(
        self, task: dict[str, Any], listed_in: str, modes: dict[str, str], page: Changes
    ) -> None:
        gid = gid_of(task)
        try:
            text = await documents.load_task_text(self.client, task)
            attachments = (
                await documents.list_attachments(self.client, gid)
                if self.settings.include_attachments
                else []
            )
        except (AsanaNotFoundError, AsanaStatusError):
            if await documents.is_task_gone(self.client, gid):
                page.items.append((f"task:{gid}", None))
                return
            raise
        chosen = [entry for entry in task_projects(task) if entry in modes]
        access = access_through(chosen, modes)
        parent = chosen[0] if chosen else listed_in
        item = task_item(self.organization_id, task, text, parent, access)
        self._add(item, text, page)
        self._add_files(attachments, item, page)
