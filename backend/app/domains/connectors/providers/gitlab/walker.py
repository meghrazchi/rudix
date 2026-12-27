"""One page of a sync: projects in turn, and in each its files, issues, merge requests, wiki.

The cursor is plain JSON. Between runs it holds, per project, the commit and time synced last,
the access modes found then, and the wiki pages; during a run also ``run``, the exact place to
go on.

Issues use GitLab's keyset paging. Merge requests have page numbers only, so they are read oldest
update first and each page starts at the last update time seen: one that changes meanwhile
moves to the end and none is missed, as it could with page numbers.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.gitlab import files, threads
from app.domains.connectors.providers.gitlab.access import OFF
from app.domains.connectors.providers.gitlab.client import (
    GitLabClient,
    Params,
    is_plain_path,
    project_path,
)
from app.domains.connectors.providers.gitlab.normalizer import (
    ISSUE,
    MERGE_REQUEST,
    ThreadKind,
    file_item,
    file_item_id,
    format_time,
    is_short_enough,
    parse_time,
    thread_item,
    thread_item_id,
    thread_number,
    wiki_item,
    wiki_item_id,
    wiki_slug,
)
from app.domains.connectors.providers.gitlab.project import Project, read_project_access
from app.domains.connectors.providers.gitlab.settings import (
    FILES,
    ISSUES,
    MERGE_REQUESTS,
    WIKI,
    GitLabSettings,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.services.provider_adapter import ConnectorContentError

# Repeated at the start of a delta: clocks differ, and lists lag behind writes.
OVERLAP = timedelta(minutes=10)
MAX_THREADS_PER_PAGE = 30  # each one costs at least one more call
# Steps without a result are joined into one page up to this number of calls: the engine ends a
# run after many pages without items, and a quiet project has several steps.
MAX_CALLS_BEFORE_STEP = 10
MAX_SAME_TIME_PAGES = 1000
# A larger wiki does not fit in the cursor; its deleted pages wait for the next full pass.
MAX_KNOWN_WIKI_PAGES = 500
CHANGED_FILES = "changed_files"


class FullPassNeeded(Exception):
    """Changes alone cannot show everything that was removed; all has to be read again."""


@dataclass
class Changes:
    """Changed items by id; None marks a removed one."""

    items: list[tuple[str, NormalizedExternalItem | None]] = field(default_factory=list)
    cursor: dict[str, Any] = field(default_factory=dict)
    finished: bool = False


def is_between_runs(cursor: Mapping[str, Any]) -> bool:
    return "projects" in cursor and "run" not in cursor


def _off(modes: Mapping[str, str]) -> set[str]:
    return {kind for kind, mode in modes.items() if mode == OFF}


class Walker:
    def __init__(
        self,
        client: GitLabClient,
        settings: GitLabSettings,
        *,
        organization_id: str,
        page_size: int,
        now: datetime,
    ) -> None:
        self.client = client
        self.settings = settings
        self.organization_id = organization_id
        self.page_size = max(1, min(page_size, 100))
        self.now = now

    async def next_page(self, cursor: Mapping[str, Any]) -> Changes:
        """Work off one page; an empty cursor starts from the beginning."""
        fingerprint = self.settings.fingerprint()
        if cursor and cursor.get("config") != fingerprint:
            raise FullPassNeeded
        synced: dict[str, Any] = dict(cursor.get("projects") or {})
        run: dict[str, Any] = dict(cursor.get("run") or {"index": 0})
        page = Changes()
        while run["index"] < len(self.settings.projects):
            run = await self._advance(run, synced, page)
            if page.items or self.client.calls >= MAX_CALLS_BEFORE_STEP:
                break
        page.cursor = {"config": fingerprint, "projects": synced}
        page.finished = run["index"] == len(self.settings.projects)
        if not page.finished:
            page.cursor["run"] = run
        return page

    async def _advance(
        self, run: dict[str, Any], synced: dict[str, Any], page: Changes
    ) -> dict[str, Any]:
        """One step of the project in work; a project that is done is noted in ``synced``."""
        key = self.settings.projects[run["index"]]
        known = synced.get(key)
        if "project" not in run:
            run = await self._open(key, known, run["index"])
        if run["steps"] and await self._step(Project(**run["project"]), run, page, known):
            run["steps"], run["at"] = run["steps"][1:], {}
        if run["steps"]:
            return run
        synced[key] = {
            "modes": run["project"]["modes"],
            "members_readable": run["project"]["members_readable"],
            "commit": run["commit"],
            "history": run["history"],
            "since": run["started"],
            "wiki": run["wiki"],
        }
        return {"index": run["index"] + 1}

    async def _open(self, key: str, known: dict[str, Any] | None, index: int) -> dict[str, Any]:
        """Fix the commit and the times this run works with, so that its pages fit together."""
        project = await read_project_access(self.client, key, self.settings.kinds)
        if known is not None and _off(known["modes"]) != _off(project.modes):
            raise FullPassNeeded  # what was switched off has to go
        # Changed access concerns every item, so all of them are sent again.
        everything = known is None or (known["modes"], known["members_readable"]) != (
            project.modes,
            project.members_readable,
        )
        head = None
        steps: list[str] = []
        if project.modes[FILES] != OFF:
            head = await files.head_commit(self.client, project)
            before = known["commit"] if known is not None else None
            if before is not None and head is None:
                raise FullPassNeeded
            if head is not None:
                if before is not None and before != head.sha:
                    steps.append(CHANGED_FILES)  # names the removed ones too
                if everything or before is None:
                    steps.append(FILES)
        steps += [k for k in (ISSUES, MERGE_REQUESTS, WIKI) if project.modes[k] != OFF]
        if known is None:
            history = format_time(self.settings.history_start(self.now))
        else:
            history = known["history"]
        since = history
        if known is not None and not everything:
            since = max(history, format_time(parse_time(known["since"]) - OVERLAP))
        return {
            "index": index,
            "project": project.to_dict(),
            "steps": steps,
            "at": {},  # the place inside the first step
            "commit": head.sha if head else None,
            "changed_at": head.date if head else None,
            "started": format_time(self.now),
            "history": history,
            "since": since,
            "wiki": None,
        }

    async def _step(
        self, project: Project, run: dict[str, Any], page: Changes, known: dict[str, Any] | None
    ) -> bool:
        """One page of the first step; True when the step is done."""
        step = run["steps"][0]
        if step == CHANGED_FILES:
            assert known is not None
            return await self._changed_files(project, run, page, known["commit"])
        if step == FILES:
            return await self._files(project, run, page)
        if step == ISSUES:
            return await self._issues(project, run, page)
        if step == MERGE_REQUESTS:
            return await self._merge_requests(project, run, page)
        return await self._wiki(project, run, page, (known or {}).get("wiki") or [])

    def _add_files(
        self, project: Project, run: dict[str, Any], page: Changes, found: list[files.FileChange]
    ) -> None:
        for change in found:
            item = None
            if change.blob is not None:
                item = file_item(
                    self.organization_id, project, change.path, change.blob, run["changed_at"]
                )
            page.items.append((file_item_id(project.id, change.path), item))

    async def _changed_files(
        self, project: Project, run: dict[str, Any], page: Changes, before: str
    ) -> bool:
        waiting = [tuple(folder) for folder in run["at"].get("folders", [files.ROOT])]
        try:
            found, left = await files.changed_files(
                self.client,
                project,
                waiting,
                before=before,
                after=run["commit"],
                page_size=self.page_size,
                include_source_code=self.settings.include_source_code,
            )
        except files.TreeLostError:
            raise FullPassNeeded from None
        self._add_files(project, run, page, found)
        run["at"] = {"folders": [list(folder) for folder in left]}
        return not left

    async def _files(self, project: Project, run: dict[str, Any], page: Changes) -> bool:
        found, token = await files.all_files(
            self.client,
            project,
            run["commit"],
            run["at"].get("token"),
            page_size=self.page_size,
            include_source_code=self.settings.include_source_code,
        )
        self._add_files(project, run, page, found)
        run["at"] = {"token": token}
        return token is None

    async def _add_threads(
        self, kind: ThreadKind, project: Project, page: Changes, listed: list[dict[str, Any]]
    ) -> None:
        for thread in listed:
            document = await threads.load_listed(self.client, kind, project, thread)
            item = None
            if document is not None:
                item = thread_item(self.organization_id, kind, project, thread, document)
            page.items.append((thread_item_id(kind, project.id, thread_number(thread)), item))

    def _listing(self, since: str) -> Params:
        return {
            "scope": "all",
            "state": "all",
            "order_by": "updated_at",
            "sort": "asc",
            "updated_after": since,
            "per_page": min(self.page_size, MAX_THREADS_PER_PAGE),
        }

    async def _issues(self, project: Project, run: dict[str, Any], page: Changes) -> bool:
        position = run["at"].get("cursor")
        params: Params = {**self._listing(run["since"]), "pagination": "keyset"}
        if position:
            params["cursor"] = position
        listing = await self.client.get_page(project_path(project.id, "issues"), params)
        following = listing.next_value("cursor")
        if following is not None and following == position:
            raise ConnectorContentError("GitLab repeats the issue list; the sync was stopped")
        await self._add_threads(ISSUE, project, page, listing.entries)
        run["at"] = {"cursor": following}
        return following is None

    async def _merge_requests(self, project: Project, run: dict[str, Any], page: Changes) -> bool:
        since, number = run["at"].get("since", run["since"]), run["at"].get("page", 1)
        listing = await self.client.get_page(
            project_path(project.id, "merge_requests"), {**self._listing(since), "page": number}
        )
        await self._add_threads(MERGE_REQUEST, project, page, listing.entries)
        if not listing.has_next:
            return True
        last = since
        if listing.entries:
            last = format_time(parse_time(listing.entries[-1].get("updated_at")))
        if last < since or number >= MAX_SAME_TIME_PAGES:
            raise ConnectorContentError(
                "GitLab repeats the merge request list; the sync was stopped"
            )
        # Several pages with the same time are counted, any later time starts a new list.
        run["at"] = {"since": last, "page": number + 1 if last == since else 1}
        return False

    async def _wiki(
        self, project: Project, run: dict[str, Any], page: Changes, known: list[str]
    ) -> bool:
        """The list has no pages and no times: it comes whole, and is sent on in parts by slug."""
        listing = await self.client.get_page(
            project_path(project.id, "wikis"), {"with_content": "true"}
        )
        if listing.has_next:
            raise ConnectorContentError("GitLab sent only a part of the wiki; it was not synced")
        pages = {
            slug: entry
            for entry in listing.entries
            if is_plain_path(slug := wiki_slug(entry)) and is_short_enough(slug)
        }
        after = run["at"].get("after")
        if after is None:
            missing = [slug for slug in known if slug not in pages]
            if is_too_much_missing(len(missing), len(known)):
                raise FullPassNeeded
            page.items += [(wiki_item_id(project.id, slug), None) for slug in missing]
        rest = sorted(slug for slug in pages if after is None or slug > after)
        for slug in rest[: self.page_size]:
            item = wiki_item(self.organization_id, project, pages[slug])
            page.items.append((item.provider_item_id, item))
        if len(rest) > self.page_size:
            run["at"] = {"after": rest[self.page_size - 1]}
            return False
        run["wiki"] = sorted(pages) if len(pages) <= MAX_KNOWN_WIKI_PAGES else None
        return True
