"""One page of a sync: repositories in turn, first their files, then issues.

The cursor is plain JSON. Between runs it holds, per repository, the commit and time synced
last and the access mode found then; during a run also ``run``, the exact place to go on.

Issues are read oldest update first, and each page starts at the last update time seen. An
issue that changes meanwhile moves to the end, so none is missed, as it could with page numbers.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.github import files, threads
from app.domains.connectors.providers.github.access import is_public
from app.domains.connectors.providers.github.client import (
    GitHubClient,
    repository_path,
)
from app.domains.connectors.providers.github.normalizer import (
    Repository,
    file_item,
    file_item_id,
    format_time,
    is_pull_request,
    issue_item,
    issue_item_id,
    issue_number,
    parse_time,
)
from app.domains.connectors.providers.github.settings import GitHubSettings
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

# Repeated at the start of a delta: clocks differ, and lists lag behind writes.
OVERLAP = timedelta(minutes=10)
# Every issue costs up to three more calls.
MAX_ISSUES_PER_PAGE = 30
MAX_SAME_TIME_PAGES = 1000
# Steps without a result are joined into one page up to this number of calls: the engine ends a
# run after many pages without items, and a quiet repository has several steps.
MAX_CALLS_BEFORE_STEP = 10


class FullPassNeeded(Exception):
    """Changes alone cannot show everything that was removed; all has to be read again."""


@dataclass
class Changes:
    """Changed items by id; None marks a removed one."""

    items: list[tuple[str, NormalizedExternalItem | None]] = field(default_factory=list)
    cursor: dict[str, Any] = field(default_factory=dict)
    finished: bool = False


async def read_repository(client: GitHubClient, key: str) -> Repository:
    """The repository with its access mode: public, restricted to a list we can read, unknown."""
    data = await client.get_repository(key)
    repository = Repository.from_api(key, data, ItemAccessMode.unknown)
    if is_public(data):
        return Repository.from_api(key, data, ItemAccessMode.public_in_source)
    try:
        await client.get_page(
            repository_path(repository.full_name, "collaborators"), {"per_page": 1}
        )
    except ConnectorPermissionError:  # also 404: only people with write access may list
        return repository
    return Repository.from_api(key, data, ItemAccessMode.restricted)


def is_between_runs(cursor: Mapping[str, Any]) -> bool:
    return "repos" in cursor and "run" not in cursor


class Walker:
    def __init__(
        self,
        client: GitHubClient,
        settings: GitHubSettings,
        *,
        organization_id: str,
        page_size: int,
        now: datetime,
    ) -> None:
        self.client = client
        self.settings = settings
        self.organization_id = organization_id
        self.page_size = max(1, page_size)
        self.now = now

    async def next_page(self, cursor: Mapping[str, Any]) -> Changes:
        """Work off one page; an empty cursor starts from the beginning."""
        fingerprint = self.settings.fingerprint()
        if cursor and cursor.get("config") != fingerprint:
            raise FullPassNeeded
        synced: dict[str, Any] = dict(cursor.get("repos") or {})
        run: dict[str, Any] = dict(cursor.get("run") or {"index": 0})
        page = Changes()
        while run["index"] < len(self.settings.repositories):
            run = await self._advance(run, synced, page)
            if page.items or self.client.calls >= MAX_CALLS_BEFORE_STEP:
                break
        page.cursor = {"config": fingerprint, "repos": synced}
        page.finished = run["index"] == len(self.settings.repositories)
        if not page.finished:
            page.cursor["run"] = run
        return page

    async def _advance(
        self, run: dict[str, Any], synced: dict[str, Any], page: Changes
    ) -> dict[str, Any]:
        """One step of the repository in work; one that is done is noted in ``synced``."""
        key = self.settings.repositories[run["index"]]
        if "repo" not in run:
            run = await self._open(key, synced.get(key), run["index"])
        repository = Repository(**run["repo"])
        if run["phase"] == "files":
            done = await self._files_page(repository, run, page)
            if done and self.settings.includes_threads:
                run["phase"] = "issues"
                done = False
        else:
            done = await self._issues_page(repository, run, page)
        if not done:
            return run
        synced[key] = {
            "id": repository.id,
            "access": repository.access,
            "commit": run["commit"],
            "history": run["history"],
            "since": run["started"],
        }
        return {"index": run["index"] + 1}

    async def _open(self, key: str, known: dict[str, Any] | None, index: int) -> dict[str, Any]:
        """Fix the commit and the times this run works with, so that its pages fit together."""
        repository = await read_repository(self.client, key)
        if known is not None and known["id"] != repository.id:
            raise FullPassNeeded  # another repository took over the name
        head = await files.head_commit(self.client, repository)
        # A changed access mode concerns every item, so all of them are sent again.
        everything = known is None or known["access"] != repository.access
        before = None
        if known is not None and known["commit"] and head and known["commit"] == head.sha:
            before = head
        elif known is not None and known["commit"]:
            before = await files.earlier_commit(self.client, repository, known["commit"])
            if before is None:
                raise FullPassNeeded  # what was deleted since then cannot be found
        if known is None:
            history = format_time(self.settings.history_start(self.now))
        else:
            history = known["history"]
        since = history
        if known is not None and not everything:
            since = max(history, format_time(parse_time(known["since"]) - OVERLAP))
        return {
            "index": index,
            "repo": repository.to_dict(),
            "phase": "files",
            "everything": everything,
            "before": before.tree if before else None,
            "after": head.tree if head else None,
            "commit": head.sha if head else None,
            "changed_at": head.date if head else None,
            "offset": 0,
            "started": format_time(self.now),
            "history": history,
            "since": since,
            "page": 1,
        }

    async def _files_page(self, repository: Repository, run: dict[str, Any], page: Changes) -> bool:
        changes = await files.file_changes(
            self.client,
            repository,
            before=run["before"],
            after=run["after"],
            everything=run["everything"],
            include_source_code=self.settings.include_source_code,
        )
        start: int = run["offset"]
        end = start + self.page_size
        for change in changes[start:end]:
            item = None
            if change.blob is not None:
                item = file_item(
                    self.organization_id, repository, change.path, change.blob, run["changed_at"]
                )
            page.items.append((file_item_id(repository.key, change.path), item))
        run["offset"] = end
        return end >= len(changes)

    async def _issues_page(
        self, repository: Repository, run: dict[str, Any], page: Changes
    ) -> bool:
        listing = await self.client.get_page(
            repository_path(repository.full_name, "issues"),
            {
                "state": "all",
                "sort": "updated",
                "direction": "asc",
                "since": run["since"],
                "per_page": min(self.page_size, MAX_ISSUES_PER_PAGE),
                "page": run["page"],
            },
        )
        for issue in listing.entries:
            pull_request = is_pull_request(issue)
            if not (
                self.settings.include_pull_requests
                if pull_request
                else self.settings.include_issues
            ):
                continue
            document = await threads.load_listed(self.client, repository, issue)
            item = None
            if document is not None:
                item = issue_item(self.organization_id, repository, issue, document)
            page.items.append((issue_item_id(repository.key, issue_number(issue)), item))
        if not listing.has_next:
            return True
        last = run["since"]
        if listing.entries:
            last = format_time(parse_time(listing.entries[-1].get("updated_at")))
        if last > run["since"]:
            run["since"], run["page"] = last, 1
        else:  # many issues of the same second
            run["page"] += 1
        if last < run["since"] or run["page"] > MAX_SAME_TIME_PAGES:
            raise ConnectorContentError("GitHub repeats the issue list; the sync was stopped")
        return False
