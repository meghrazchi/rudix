"""One page of a sync: repositories in turn, and in each its files, then its pull requests.

The cursor is plain JSON. Between runs it holds, per repository, the commit and time synced last and
the access mode found then; during a run also ``run``, the exact place to go on.

Pull requests are read oldest update first, and each page starts at the last update time seen: one
that changes meanwhile moves to the end and none is missed, as it could with numbered pages.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.bitbucket import files, pull_requests
from app.domains.connectors.providers.bitbucket.client import BitbucketClient, repository_path
from app.domains.connectors.providers.bitbucket.normalizer import (
    file_item,
    file_item_id,
    format_time,
    parse_time,
    pull_request_item,
)
from app.domains.connectors.providers.bitbucket.repository import (
    Repository,
    head_commit,
    read_repository_access,
)
from app.domains.connectors.providers.bitbucket.settings import (
    FILES,
    PULL_REQUESTS,
    BitbucketSettings,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

# Repeated at the start of a delta: clocks differ, and lists lag behind writes.
OVERLAP = timedelta(minutes=10)
# Steps without a result are joined into one page up to this number of calls: the engine ends a
# run after many pages without items, and a quiet repository has several steps.
MAX_CALLS_BEFORE_STEP = 10
# Bitbucket takes no fewer than ten, and each pull request costs one more call.
MIN_PULL_REQUESTS, MAX_PULL_REQUESTS = 10, 15
_STATES = 'state IN ("OPEN", "MERGED", "DECLINED", "SUPERSEDED")'
CHANGED_FILES = "changed_files"

# Keeps the text of a listed item for its download, which often follows at once; None forgets it.
Remember = Callable[[NormalizedExternalItem, bytes | None], None]


class FullPassNeeded(Exception):
    """Changes alone cannot show everything that was removed; all has to be read again."""


@dataclass
class Changes:
    """Changed items by id; None marks a removed one."""

    items: list[tuple[str, NormalizedExternalItem | None]] = field(default_factory=list)
    cursor: dict[str, Any] = field(default_factory=dict)
    finished: bool = False


def is_between_runs(cursor: Mapping[str, Any]) -> bool:
    return "repos" in cursor and "run" not in cursor


class Walker:
    def __init__(
        self,
        client: BitbucketClient,
        settings: BitbucketSettings,
        *,
        organization_id: str,
        page_size: int,
        now: datetime,
        remember: Remember,
    ) -> None:
        self.client = client
        self.settings = settings
        self.organization_id = organization_id
        self.page_size = max(1, page_size)
        self.now = now
        self.remember = remember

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
        if page.finished and not synced:
            raise ConnectorPermissionError(
                "None of the chosen Bitbucket repositories can be read; connect again with an "
                "account that can read them, or choose others"
            )
        if not page.finished:
            page.cursor["run"] = run
        return page

    async def _advance(
        self, run: dict[str, Any], synced: dict[str, Any], page: Changes
    ) -> dict[str, Any]:
        """One step of the repository in work; one that is done is noted in ``synced``."""
        key = self.settings.repositories[run["index"]]
        known = synced.get(key)
        if "repo" not in run:
            try:
                run = await self._open(key, known, run["index"])
            except ConnectorPermissionError:
                if known is not None:
                    raise FullPassNeeded from None  # only a full pass finds what to remove
                return {"index": run["index"] + 1}
        if run["steps"]:
            at = await self._step(Repository(**run["repo"]), run, page, known)
            run["at"] = at or {}
            if at is None:
                run["steps"] = run["steps"][1:]
        if run["steps"]:
            return run
        synced[key] = {
            "mode": run["repo"]["mode"],
            "commit": run["commit"],
            "history": run["history"],
            "since": run["started"],
        }
        return {"index": run["index"] + 1}

    async def _open(self, key: str, known: dict[str, Any] | None, index: int) -> dict[str, Any]:
        """Fix the commit and the times this run works with, so that its pages fit together."""
        repository = await read_repository_access(self.client, key)
        # A changed access mode concerns every item, so all of them are sent again.
        everything = known is None or known["mode"] != repository.mode
        head = None
        steps: list[str] = []
        if FILES in self.settings.kinds:
            head = await head_commit(self.client, repository)
            before = known["commit"] if known is not None else None
            if before is not None and head is None:
                raise FullPassNeeded
            if head is not None:
                if before is not None and before != head.sha:
                    steps.append(CHANGED_FILES)  # names the removed ones too
                if everything or before is None:
                    steps.append(FILES)
        if PULL_REQUESTS in self.settings.kinds:
            steps.append(PULL_REQUESTS)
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
            "steps": steps,
            "at": {},  # the place inside the first step
            "commit": head.sha if head else None,
            "changed_at": head.date if head else None,
            "started": format_time(self.now),
            "history": history,
            "since": since,
        }

    async def _step(
        self,
        repository: Repository,
        run: dict[str, Any],
        page: Changes,
        known: dict[str, Any] | None,
    ) -> dict[str, Any] | None:
        """One page of the first step; returns the place to go on, None when it is done."""
        step, at = run["steps"][0], run["at"]
        if step == PULL_REQUESTS:
            return await self._pull_requests(repository, run["since"], at, page)
        if step == FILES:
            found, following = await files.listed_files(
                self.client,
                repository.key,
                run["commit"],
                at,
                limit=self.page_size,
                include_source_code=self.settings.include_source_code,
            )
        else:
            assert known is not None
            try:
                found, following = await files.changed_files(
                    self.client,
                    repository.key,
                    at,
                    before=known["commit"],
                    after=run["commit"],
                    limit=self.page_size,
                    include_source_code=self.settings.include_source_code,
                )
            except files.CommitLostError:
                raise FullPassNeeded from None
        for change in found:
            item = None
            if change.text is not None or change.refused:
                item = file_item(
                    self.organization_id, repository, change.path, change.text, run["changed_at"]
                )
                self.remember(item, change.text)
            page.items.append((file_item_id(repository.key, change.path), item))
        return following

    async def _pull_requests(
        self, repository: Repository, start: str, at: dict[str, Any], page: Changes
    ) -> dict[str, Any] | None:
        since: str = at.get("since", start)
        listing = await self.client.get_page(
            repository_path(repository.key, "pullrequests"),
            {
                "q": f"{_STATES} AND updated_on >= {since}",
                "sort": "updated_on",
                "pagelen": max(MIN_PULL_REQUESTS, min(self.page_size, MAX_PULL_REQUESTS)),
            },
            next_url=at.get("next"),
        )
        previous = ""
        for entry in listing.entries:
            document = await pull_requests.load_document(self.client, repository, entry)
            item = pull_request_item(self.organization_id, repository, entry, document)
            self.remember(item, document.text.encode("utf-8"))
            page.items.append((item.provider_item_id, item))
            updated = format_time(item.updated_at)
            if updated < previous:
                raise ConnectorContentError(
                    "Bitbucket sent pull requests in another order than asked for"
                )
            previous = updated
        if listing.next_url is None:
            return None
        # Entries of one moment go on with the next page, any later time starts a new list.
        return (
            {"since": previous} if previous > since else {"since": since, "next": listing.next_url}
        )
