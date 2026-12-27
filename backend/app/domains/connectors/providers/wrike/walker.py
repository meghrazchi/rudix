"""One page of a sync: first the projects, then the tasks of each chosen location.

A delta then also reads the tasks that got a comment or a file, which may not change the date of
a task, and everything in folders that are new. The cursor is plain JSON. Between runs it holds when
the last run started, short digests of the folders and people then (``state``), and the locations
whose tasks could not be listed; during a run ``run``, the exact place to go on.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.wrike.client import (
    Params,
    WrikeClient,
    WrikeRejectedError,
    WrikeTooLargeError,
)
from app.domains.connectors.providers.wrike.config import WrikeSettings, is_id
from app.domains.connectors.providers.wrike.documents import TaskReader
from app.domains.connectors.providers.wrike.normalizer import (
    attachment_item,
    parse_time,
    project_item,
    project_text,
)
from app.domains.connectors.providers.wrike.reader import UNREADABLE, Scope
from app.domains.connectors.providers.wrike.state import compare, folders_state, people_state
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import ConnectorContentError

# Repeated at the start of a delta: clocks differ, and lists lag behind writes.
OVERLAP = timedelta(minutes=10)
# Wrike lists new comments of at most seven days.
MAX_DELTA_AGE = timedelta(days=6)
# A longer list of new comments may be cut; it is asked again for shorter times.
MAX_NEW_COMMENTS = 1000
MAX_COMMENT_CALLS = 40
MAX_NEW_TASKS = 5000
MAX_NEW_FOLDERS = 500
# A task costs up to two more calls, and Wrike allows 400 a minute.
MAX_PER_PAGE = 20
# A page without items goes on until about this many calls were made.
CALLS_PER_PAGE = 15
MAX_RESTARTS = 3
_LIST_FIELDS = '["description","hasAttachments","parentIds","sharedIds","superParentIds",'
_LIST_FIELDS += '"superTaskIds","responsibleIds"]'


class FullPassNeeded(Exception):
    """Changes alone cannot show everything that was removed; all has to be read again."""


@dataclass
class Changes:
    """Changed items by id; None marks a removed one."""

    items: dict[str, NormalizedExternalItem | None] = field(default_factory=dict)
    cursor: dict[str, Any] = field(default_factory=dict)
    finished: bool = False


def is_between_runs(cursor: Mapping[str, Any]) -> bool:
    return "since" in cursor and "run" not in cursor


def iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _range(start: datetime, end: datetime | None = None) -> str:
    wanted = {"start": iso(start)}
    if end is not None:
        wanted["end"] = iso(end)
    return json.dumps(wanted)


class Walker:
    def __init__(
        self,
        client: WrikeClient,
        settings: WrikeSettings,
        scope: Scope,
        *,
        organization_id: str,
        page_size: int,
        now: datetime,
        remember: Callable[[str, str, str], None],
    ) -> None:
        self.client = client
        self.settings = settings
        self.scope = scope
        self.organization_id = organization_id
        self.page_size = max(1, min(page_size, MAX_PER_PAGE))
        self.now = now
        self.remember = remember
        self.tasks = TaskReader(client, settings, scope, organization_id, remember)

    async def next_page(self, cursor: Mapping[str, Any]) -> Changes:
        """Work off one page; an empty cursor starts from the beginning."""
        fingerprint = self.settings.fingerprint(self.client.host)
        if cursor and cursor.get("config") != fingerprint:
            raise FullPassNeeded
        since: str | None = cursor.get("since")
        run: dict[str, Any] = dict(cursor.get("run") or await self._start(cursor, since))
        page = Changes()
        while run["phase"] != "done":
            run = await self._step(run, since, page)
            if page.items or self.client.calls >= CALLS_PER_PAGE:
                break
        page.cursor = {"config": fingerprint}
        page.finished = run["phase"] == "done"
        if page.finished:
            failed = run.get("failed", [])
            if since is not None and failed != cursor.get("failed", []):
                # Changes there were missed, now or while the location was closed before.
                raise FullPassNeeded
            page.cursor.update(
                since=run["started"], people=run["people"], tree=run["tree"], failed=failed
            )
        else:
            page.cursor["run"] = run
            if since is not None:
                page.cursor.update(since=since, failed=cursor.get("failed", []))
        return page

    async def _start(self, cursor: Mapping[str, Any], since: str | None) -> dict[str, Any]:
        run = {
            "started": iso(self.now),
            "people": people_state(self.scope),
            "tree": folders_state(self.scope),
            "phase": "projects",
            "index": 0,
        }
        if since is None:
            return run
        found = compare(self.scope, cursor.get("people"), cursor.get("tree"))
        if found is None or self.now - parse_time(since) > MAX_DELTA_AGE:
            raise FullPassNeeded
        start = parse_time(since) - OVERLAP
        comments = await self._new_comments(start, self.now, [MAX_COMMENT_CALLS])
        files = (
            await self.client.entries("/attachments", {"createdDate": _range(start, self.now)})
            if self.settings.include_attachments
            else []
        )
        entries = comments + files
        tasks = sorted({e["taskId"] for e in entries if is_id(e.get("taskId"))})
        if len(tasks) > MAX_NEW_TASKS or len(found.touched) > MAX_NEW_FOLDERS:
            raise FullPassNeeded
        folders = {e["folderId"] for e in files if is_id(e.get("folderId"))}
        return {
            **run,
            "tasks": tasks,
            "added": list(found.added),
            "folders": sorted(folders.union(found.touched)),
        }

    async def _new_comments(
        self, start: datetime, end: datetime, left: list[int]
    ) -> list[dict[str, Any]]:
        """The comments of a time, in halves when Wrike may have cut the list."""
        if left[0] == 0:
            raise FullPassNeeded
        left[0] -= 1
        found = await self.client.entries(
            "/comments", {"createdDate": _range(start, end), "limit": MAX_NEW_COMMENTS}
        )
        if len(found) < MAX_NEW_COMMENTS:
            return found
        middle = start + (end - start) / 2
        earlier = await self._new_comments(start, middle, left)
        return earlier + await self._new_comments(middle, end, left)

    async def _step(self, run: dict[str, Any], since: str | None, page: Changes) -> dict[str, Any]:
        if run["phase"] == "projects":
            return await self._projects_step(run, since, page)
        if run["phase"] == "tasks":
            return await self._tasks_step(run, self.scope.roots, since, page)
        if run["phase"] == "added":
            return await self._tasks_step(run, run["added"], None, page)
        start = run["index"]
        wanted = run["tasks"][start : start + self.page_size]
        await self.tasks.add_by_id(wanted, page.items)
        end = start + self.page_size
        return {**run, "index": end, "phase": "new" if end < len(run["tasks"]) else "done"}

    async def _projects_step(
        self, run: dict[str, Any], since: str | None, page: Changes
    ) -> dict[str, Any]:
        projects = self.scope.projects()
        start = run["index"]
        end = start + self.page_size
        for folder_id in projects[start:end]:
            folder = self.scope.tree.folders[folder_id]
            if since is not None and folder_id not in run["folders"]:
                if parse_time(folder.updated) < parse_time(since) - OVERLAP:
                    continue
            await self._project(folder_id, page)
        if end < len(projects):
            return {**run, "index": end}
        return {**run, "phase": "tasks", "index": 0}

    async def _project(self, folder_id: str, page: Changes) -> None:
        folder = self.scope.tree.folders[folder_id]
        text = project_text(folder, self.scope.tree.directory.names)
        item = project_item(
            self.organization_id,
            self.client.host,
            folder,
            text,
            self.scope.tree.folder_access(folder_id),
        )
        self.remember(item.provider_item_id, item.content_hash, text)
        page.items[item.provider_item_id] = item
        if not self.settings.include_attachments:
            return
        try:
            attachments = await self.client.entries(f"/folders/{folder_id}/attachments")
        except UNREADABLE:
            return
        for attachment in attachments:
            found = attachment_item(self.organization_id, attachment, item)
            if found is not None:
                page.items[found.provider_item_id] = found

    async def _tasks_step(
        self, run: dict[str, Any], roots: Sequence[str], since: str | None, page: Changes
    ) -> dict[str, Any]:
        """The next tasks of ``roots``: those changed ``since``, or all."""
        place = {k: v for k, v in run.items() if k not in {"token", "restarts"}}
        index = run["index"]
        if index >= len(roots):
            # A location that could be read before this restart cannot be read now.
            return self._after_root(place, len(roots))
        token = run.get("token")
        try:
            listing = await self._list(roots[index], since, token)
        except UNREADABLE as exc:
            if token is not None and isinstance(exc, WrikeRejectedError):
                # The position in the list ran out: start this location again.
                restarts = run.get("restarts", 0) + 1
                if restarts > MAX_RESTARTS:
                    raise ConnectorContentError("Wrike lost the place in a task list") from None
                return {**place, "restarts": restarts}
            if run["phase"] == "added":
                raise FullPassNeeded from None
            failed = sorted({*run.get("failed", []), roots[index]})
            if len(failed) >= len(roots):
                raise
            return self._after_root({**place, "failed": failed}, len(roots))
        for task in listing[0]:
            await self.tasks.add(task, page.items)
        if listing[1] is None:
            return self._after_root(place, len(roots))
        if listing[1] == token:
            raise ConnectorContentError("Wrike sent the same page again and again")
        following = {**place, "token": listing[1]}
        if "restarts" in run:
            following["restarts"] = run["restarts"]
        return following

    @staticmethod
    def _after_root(place: dict[str, Any], count: int) -> dict[str, Any]:
        """The next location, or the next phase that has something to read."""
        index = place["index"] + 1
        if index < count:
            return {**place, "index": index}
        if place["phase"] == "tasks" and place.get("added"):
            return {**place, "phase": "added", "index": 0}
        return {**place, "phase": "new" if place.get("tasks") else "done", "index": 0}

    async def _list(
        self, root: str, since: str | None, token: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """A page of tasks, in smaller pages when Wrike's answer is too large."""
        size = self.page_size
        while True:
            params: Params = {
                "descendants": "true",
                "subTasks": "true",
                "sortField": "CreatedDate",
                "sortOrder": "Asc",
                "descriptionFormat": "Markdown",
                "fields": _LIST_FIELDS,
                "pageSize": size,
            }
            if since is not None:
                params["updatedDate"] = _range(parse_time(since) - OVERLAP)
            if token is not None:
                params["nextPageToken"] = token
            try:
                page = await self.client.page(f"/folders/{root}/tasks", params)
            except WrikeTooLargeError:
                if size == 1:
                    raise
                size //= 2
                continue
            return page.entries, page.token
