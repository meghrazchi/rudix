"""One page of a sync: the tasks of the chosen Spaces, then the Docs.

The cursor is plain JSON. Between runs it holds ``since`` (when the last run started), the
Spaces that could be opened then, and ``full_at`` and ``tasks`` (when the last full pass started
and how many tasks it saw); during a run also ``run``, the exact place to go on.

Changes do not name deletions, moves, or new sharing, so a delta asks for a full pass when the
last one is too old (``full_pass_is_due``).

Tasks are listed by creation time, which never changes, so edits during a run do not move them.
A deletion during a run moves the tasks behind it forward. ``tail`` therefore names the tasks read
last: each step goes on right behind them, also when they moved to the page before. When all of
them are gone the run goes on where it was, and a full pass follows. The engine reads every
missing item by id (``find_gone``) before it removes it.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.clickup import api, docs_reader
from app.domains.connectors.providers.clickup.access import Person
from app.domains.connectors.providers.clickup.client import (
    ClickUpClient,
    ClickUpDeniedError,
    ClickUpNotFoundError,
    Params,
    rows,
)
from app.domains.connectors.providers.clickup.config import ClickUpSettings
from app.domains.connectors.providers.clickup.normalizer import (
    file_item,
    page_item,
    page_text,
    parse_time,
    task_item,
    task_text,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

# Repeated at the start of a delta: clocks differ, and lists lag behind writes.
OVERLAP = timedelta(minutes=10)
MAX_TASKS_PER_PAGE = 10
# No more tasks or Docs are started after this many calls; the lowest limit is 100 a minute.
CALL_BUDGET = 40
MAX_LIST_PAGES = 100_000
MAX_EMPTY_PAGES = 5
TAIL = 20
# How old the last full pass may get, by the tasks it saw. A task costs about four calls, so the
# lowest limit of 100 a minute reads about 1,500 an hour: a full pass takes at most a quarter of
# its interval up to 27,000 tasks. Never longer than seven days.
FULL_PASS_INTERVALS = ((9_000, timedelta(hours=24)), (27_000, timedelta(hours=72)))
LONGEST_INTERVAL = timedelta(days=7)
# Carried from one run to the next.
_KEPT = ("started", "spaces", "full_at", "tasks")


class FullPassNeeded(Exception):
    """Changes alone cannot show what was removed; all has to be read again."""


@dataclass
class Changes:
    items: list[NormalizedExternalItem] = field(default_factory=list)
    cursor: dict[str, Any] = field(default_factory=dict)
    finished: bool = False


def full_pass_is_due(cursor: Mapping[str, Any], now: datetime) -> bool:
    """Of a cursor between runs."""
    tasks: int = cursor.get("tasks", 0)
    full_at: int = cursor.get("full_at", 0)
    interval = next(
        (every for most, every in FULL_PASS_INTERVALS if tasks <= most), LONGEST_INTERVAL
    )
    return _millis(now) - full_at >= _millis_of(interval)


def is_between_runs(cursor: Mapping[str, Any]) -> bool:
    return "since" in cursor and "run" not in cursor


def _behind(ids: Sequence[str], tail: Collection[str]) -> int:
    """The place behind the last of ``tail``; 0 when none of them is there."""
    return max((place for place, one in enumerate(ids, 1) if one in tail), default=0)


def _millis(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


class Walker:
    def __init__(
        self,
        client: ClickUpClient,
        settings: ClickUpSettings,
        *,
        organization_id: str,
        page_size: int,
        now: datetime,
        remember: Callable[[str, str], None],
        places: Callable[[list[str]], docs_reader.Tree | None],
        keep_places: Callable[[list[str], docs_reader.Tree], None],
    ) -> None:
        self.client = client
        self.settings = settings
        self.organization_id = organization_id
        self.page_size = max(1, min(page_size, MAX_TASKS_PER_PAGE))
        self.now = now
        self.remember = remember
        self.places = places
        self.keep_places = keep_places

    async def next_page(self, cursor: Mapping[str, Any]) -> Changes:
        """Work off one page; an empty cursor starts a full pass."""
        fingerprint = self.settings.fingerprint()
        if cursor and cursor.get("config") != fingerprint:
            raise FullPassNeeded
        since: int | None = cursor.get("since")
        run: dict[str, Any] = dict(cursor.get("run") or {})
        if not run:
            run = await self._start(cursor)
        page = Changes()
        if run["phase"] == "tasks":
            run = await self._tasks(run, since, page)
        else:
            run = await self._docs(run, since, page)
        page.cursor = {"config": fingerprint}
        if run["phase"] == "done":
            page.finished = True
            page.cursor.update(
                since=run["started"],
                spaces=run["spaces"],
                full_at=run["full_at"],
                tasks=run["tasks"],
            )
        else:
            page.cursor["run"] = run
            if since is not None:
                page.cursor["since"] = since
        return page

    async def _start(self, cursor: Mapping[str, Any]) -> dict[str, Any]:
        listed = {api.id_of(one) for one in await api.spaces(self.client, self.settings.workspace)}
        open_spaces = [space for space in self.settings.spaces if space in listed]
        if not open_spaces:
            raise ClickUpDeniedError("None of the chosen ClickUp Spaces can be opened.")
        if cursor and cursor.get("spaces") != open_spaces:
            raise FullPassNeeded  # a Space was deleted, archived, or unshared
        started = _millis(self.now)
        return {
            "started": started,
            # A delta keeps what the last full pass noted.
            "full_at": cursor.get("full_at", 0) if cursor else started,
            "tasks": cursor.get("tasks", 0) if cursor else 0,
            "phase": "tasks",
            "spaces": open_spaces,
            "page": 0,
            "offset": 0,
        }

    def _after_tasks(self, run: Mapping[str, Any]) -> dict[str, Any]:
        base = {key: run[key] for key in _KEPT}
        if not self.settings.include_docs:
            return {**base, "phase": "done"}
        return {**base, "phase": "docs", "cursor": "", "offset": 0}

    async def _tasks(self, run: dict[str, Any], since: int | None, page: Changes) -> dict[str, Any]:
        params: dict[str, str | int | list[str]] = {
            "page": run["page"],
            "space_ids[]": run["spaces"],
            "order_by": "created",
            "subtasks": "true",
            "include_closed": "true",
            "include_markdown_description": "true",
        }
        if since is not None:
            params["date_updated_gt"] = since - _millis_of(OVERLAP)
        listed, last = await self._list(params)
        ids = [api.id_of(entry) for entry in listed]
        head = hash_dict(ids)[:16]
        if run["offset"] == 0 and ids and run.get("head") == head:
            raise ConnectorProviderUnavailableError("ClickUp sent the same tasks again.")
        tail: list[str] = run.get("tail", [])
        done = _behind(ids, tail)
        if tail and not done and not run.get("empty"):
            before: list[str] = []
            if run["page"]:
                earlier, _ = await self._list({**params, "page": run["page"] - 1})
                before = [api.id_of(entry) for entry in earlier]
            place = _behind(before, tail)
            if 0 < place < len(before):
                return {**run, "page": run["page"] - 1, "offset": place}
            if not place:
                run = {**run, "full_at": 0}
        first = done = done or run["offset"]
        known = await api.workspace_people(self.client, self.settings.workspace) if ids else {}
        for entry in listed[done:]:
            # At least one task a page, or a large Workspace would never move on.
            spent = done > first and self.client.calls >= CALL_BUDGET
            if done - first >= self.page_size or spent:
                break
            done += 1
            if api.space_of(entry) in run["spaces"] and not entry.get("archived"):
                await self._task(entry, known, page)
                if since is None:
                    run = {**run, "tasks": run["tasks"] + 1}
        run = {**run, "tail": [*tail, *ids[first:done]][-TAIL:]}
        if done < len(listed):
            return {**run, "offset": done}
        if last:
            return self._after_tasks(run)
        empty = 0 if ids else run.get("empty", 0) + 1
        if empty > MAX_EMPTY_PAGES or run["page"] >= MAX_LIST_PAGES:
            raise ConnectorProviderUnavailableError("The list of ClickUp tasks does not end.")
        return {**run, "page": run["page"] + 1, "offset": 0, "head": head, "empty": empty}

    async def _list(self, params: Params) -> tuple[list[dict[str, Any]], bool]:
        answer = await self.client.get_object(f"/v2/team/{self.settings.workspace}/task", params)
        listed = rows(answer, "tasks")
        last = answer.get("last_page")
        # Without the flag only an empty page is the end.
        return listed, last if isinstance(last, bool) else not listed

    async def _task(
        self, entry: dict[str, Any], known: Mapping[str, Person], page: Changes
    ) -> None:
        task_id = api.id_of(entry)
        full: dict[str, Any] = {}
        try:
            comments, note = await api.comments_or_note(self.client, task_id)
            if self.settings.include_attachments:
                full = await api.task(self.client, task_id)
        except (ClickUpNotFoundError, ClickUpDeniedError):
            return  # gone since it was listed; a full pass asks for it by id
        except ConnectorContentError:
            pass  # its files stay as they are: a full pass asks for them by id
        access = await api.access_of_task(self.client, self.settings.workspace, task_id, known)
        text = task_text(entry, comments, note=note)
        item = task_item(self.organization_id, entry, text, access)
        self.remember(item.provider_item_id, text)
        page.items.append(item)
        for attachment in full.get("attachments") or []:
            file = file_item(self.organization_id, entry, attachment, access)
            if file is not None:
                page.items.append(file)

    async def _tree(self, spaces: list[str]) -> docs_reader.Tree:
        found = self.places(spaces)
        if found is None:
            found = await docs_reader.tree(self.client, spaces)
            self.keep_places(spaces, found)
        return found

    async def _docs(self, run: dict[str, Any], since: int | None, page: Changes) -> dict[str, Any]:
        workspace = self.settings.workspace
        places = await self._tree(run["spaces"])
        listed, following = await docs_reader.doc_list(self.client, workspace, run["cursor"])
        changed_after = None if since is None else parse_time(since - _millis_of(OVERLAP))
        done = first = run["offset"]
        for doc in listed[done:]:
            if done > first and self.client.calls >= CALL_BUDGET:
                break
            done += 1
            if not docs_reader.in_tree(doc, places):
                continue
            doc_id = api.id_of(doc)
            try:
                pages = await docs_reader.pages_of(self.client, workspace, doc_id)
            except (ClickUpNotFoundError, ClickUpDeniedError):
                continue
            for entry in pages:
                text = page_text(entry)
                item = page_item(self.organization_id, workspace, doc_id, entry, text)
                if changed_after is None or item.updated_at > changed_after:
                    self.remember(item.provider_item_id, text)
                    page.items.append(item)
        if done < len(listed):
            return {**run, "offset": done}
        if following:
            return {**run, "cursor": following, "offset": 0}
        return {**{key: run[key] for key in _KEPT}, "phase": "done"}


def _millis_of(span: timedelta) -> int:
    return int(span.total_seconds() * 1000)
