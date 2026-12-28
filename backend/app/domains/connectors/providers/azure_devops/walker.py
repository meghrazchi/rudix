"""One page of a sync: projects in turn, each with its files, work items, and pull requests.

The cursor is plain JSON. Between runs it holds, per project, what was synced last (the commit of
every repository and wiki, the time of the last run, the recycle bin); during a run also ``run``,
the exact place to go on. Work items are read by rising number and never by page number, so none
is missed when some change meanwhile.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.azure_devops import git, pulls, work_items
from app.domains.connectors.providers.azure_devops.access import access_mode
from app.domains.connectors.providers.azure_devops.client import AzureDevOpsClient, as_object
from app.domains.connectors.providers.azure_devops.config import AzureDevOpsSettings, ProjectRef
from app.domains.connectors.providers.azure_devops.normalizer import (
    Document,
    GitSource,
    Project,
    file_item,
    file_item_id,
    format_time,
    parse_time,
    pull_request_item,
    work_item,
    work_item_id,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import ConnectorContentError

# Repeated at the start of a delta: clocks differ, and queries can lag behind writes.
OVERLAP = timedelta(minutes=10)
# Each costs one more call for its comments, a pull request sometimes two.
MAX_WORK_ITEMS_PER_PAGE = 15
MAX_PULLS_PER_PAGE = 8
MAX_DELETIONS_PER_PAGE = 200
# Steps without a result are joined into one page up to this number of calls.
MAX_CALLS_BEFORE_STEP = 8
# After this many calls a page ends behind the item in work, which takes six more at most.
MAX_CALLS_PER_PAGE = 20
MAX_REMEMBERED_TEXT = 200_000
Run = dict[str, Any]


class FullPassNeeded(Exception):
    """Changes alone cannot show everything that was removed; all has to be read again."""


@dataclass(frozen=True)
class Memories:
    """What saves calls when it is still there; everything can be read again."""

    texts: ScopedMemory[str]
    files: ScopedMemory[dict[str, str]]
    sources: ScopedMemory[tuple[GitSource, ...]]


@dataclass
class Changes:
    """Changed items by id; None marks a removed one."""

    items: list[tuple[str, NormalizedExternalItem | None]] = field(default_factory=list)
    cursor: dict[str, Any] = field(default_factory=dict)
    finished: bool = False


def is_between_runs(cursor: Mapping[str, Any]) -> bool:
    return "projects" in cursor and "run" not in cursor


async def read_project(client: AzureDevOpsClient, ref: ProjectRef) -> Project:
    data = as_object(await client.get(ref.organization, "_apis", "projects", ref.project_id))
    name = str(data.get("name") or "").strip()
    if not name:
        raise ConnectorContentError("Azure DevOps sent a project without its fields")
    return Project(ref, name, access_mode(data))


class Walker:
    def __init__(
        self,
        client: AzureDevOpsClient,
        settings: AzureDevOpsSettings,
        *,
        credential: dict[str, Any],
        memories: Memories,
        organization_id: str,
        page_size: int,
        now: datetime,
    ) -> None:
        self.client = client
        self.settings = settings
        self.credential = credential
        self.memories = memories
        self.organization_id = organization_id
        self.page_size = max(1, page_size)
        self.now = now

    async def next_page(self, cursor: Mapping[str, Any]) -> Changes:
        """Work off one page; an empty cursor starts from the beginning."""
        fingerprint = self.settings.fingerprint()
        if cursor and cursor.get("config") != fingerprint:
            raise FullPassNeeded
        # A page that fails is asked for again with the same cursor, so that one stays as it is.
        synced: dict[str, Any] = dict(cursor.get("projects") or {})
        run: Run = deepcopy(cursor.get("run") or {"index": 0})
        page = Changes()
        while run["index"] < len(self.settings.projects):
            ref = self.settings.projects[run["index"]]
            if "phase" not in run:
                run = await self._open(ref, synced.get(ref.key), run["index"])
            elif run["phase"] == "done":
                synced[ref.key] = run["state"]
                run = {"index": run["index"] + 1}
                continue
            project = Project(ref, run["name"], run["access"])
            await self._step(project, synced.get(ref.key) or {}, run, page)
            if page.items or self.client.must_pause or self.client.calls >= MAX_CALLS_BEFORE_STEP:
                break
        page.cursor = {"config": fingerprint, "projects": synced}
        page.finished = run["index"] == len(self.settings.projects)
        if not page.finished:
            page.cursor["run"] = run
        return page

    async def _open(self, ref: ProjectRef, known: dict[str, Any] | None, index: int) -> Run:
        """Fix the times and the state this run works with, so that its pages fit together."""
        project = await read_project(self.client, ref)
        # Another access mode or name concerns every item, so all of them are sent again.
        everything = known is None or [known["name"], known["access"]] != [
            project.name,
            project.access,
        ]
        started = format_time(self.now)
        history = known["history"] if known else format_time(self.settings.history_start(self.now))
        since = history
        if known and not everything:
            since = max(history, format_time(parse_time(known["since"]) - OVERLAP))
        run: Run = {
            "index": index,
            "name": project.name,
            "access": project.access,
            "first": known is None,
            "every": everything,
            "since": since,
            "phase": "git",
            "after": "",
            "state": {
                "name": project.name,
                "access": project.access,
                "history": history,
                "since": started,
                "git": {},
                "bin": known["bin"] if known else None,
            },
        }
        sources = await self._sources(ref, started)
        if known and set(known["git"]) - {source.key for source in sources}:
            raise FullPassNeeded  # a repository or wiki is gone, and its items with it
        if self.settings.include_work_items and known is None:
            run["state"]["bin"] = await work_items.deleted_ids(self.client, ref)
        return run

    async def _sources(self, ref: ProjectRef, started: str) -> tuple[GitSource, ...]:
        """Repositories and wikis of a project as this run sees them, in a fixed order."""
        if not self.settings.reads_git:
            return ()
        key = (ref.key, started)
        found = self.memories.sources.get(self.credential, key)
        if found is None:
            repositories: list[GitSource] = []
            wikis: list[GitSource] = []
            if self.settings.include_wikis:
                wikis = await git.read_wikis(self.client, ref)
            if self.settings.include_files or self.settings.include_pull_requests:
                repositories = git.without_wiki_folders(
                    await git.read_repositories(self.client, ref), wikis
                )
            found = tuple(sorted([*repositories, *wikis], key=lambda source: source.key))
            self.memories.sources.put(self.credential, key, found)
        return found

    async def _step(self, project: Project, known: dict[str, Any], run: Run, page: Changes) -> None:
        if run["phase"] == "git":
            await self._git_step(project, known, run, page)
        elif run["phase"] == "work":
            await self._work_step(project, run, page)
        elif run["phase"] == "bin":
            await self._bin_step(project, run, page)
        else:
            await self._pulls_step(project, known, run, page)

    def _page_is_full(self) -> bool:
        return self.client.must_pause or self.client.calls >= MAX_CALLS_PER_PAGE

    def _after_git(self, run: Run) -> None:
        run["phase"] = "work" if self.settings.include_work_items else "pulls"
        run["after"] = ""
        run["number"] = 0

    # -- files and wiki pages ----------------------------------------------------------------

    async def _next_source(
        self, project: Project, run: Run, *, kinds: tuple[str, ...]
    ) -> GitSource | None:
        """The source in work, or the first one after the last that was finished."""
        sources = await self._sources(project.ref, run["state"]["since"])
        if current := run.get("source"):
            for source in sources:
                if source.key == current:
                    return source
            raise FullPassNeeded  # it disappeared while it was read
        waiting = (s for s in sources if s.key > run["after"] and s.kind in kinds)
        return next(waiting, None)

    async def _git_step(
        self, project: Project, known: dict[str, Any], run: Run, page: Changes
    ) -> None:
        source = await self._next_source(project, run, kinds=("repo", "wiki"))
        if source is None:
            self._after_git(run)
            return
        old = (known.get("git") or {}).get(source.key)
        if old and old["scope"] != source.scope():
            raise FullPassNeeded  # another branch or folder is read now
        if "source" not in run:
            commit = None
            if source.kind == "wiki" or self.settings.include_files:
                commit = await git.head_commit(self.client, project.ref, source)
            run["source"], run["offset"] = source.key, 0
            run["commit"] = [commit.sha, commit.date] if commit else None
        every = run["every"] or old is None or old["name"] != source.name
        before = old["commit"] if old else None
        after = run["commit"][0] if run["commit"] else None
        start: int = run["offset"]
        end = start + self.page_size
        changes = await self._file_changes(project.ref, source, before, after, every=every)
        for path, blob in changes[start:end]:
            item = None
            if blob is not None:
                item = file_item(
                    self.organization_id, project, source, path, blob, run["commit"][1]
                )
            page.items.append((file_item_id(project.ref, source, path), item))
        run["offset"] = end
        if end >= len(changes):
            state = {"commit": after, "name": source.name, "scope": source.scope()}
            run["state"]["git"] = {**run["state"]["git"], source.key: state}
            run["after"] = source.key
            for name in ("source", "offset", "commit"):
                del run[name]

    async def _files(
        self, ref: ProjectRef, source: GitSource, commit: str | None
    ) -> dict[str, str]:
        if commit is None:
            return {}
        key = (ref.key, source, commit)
        found = self.memories.files.get(self.credential, key)
        if found is None:
            found = await git.list_files(self.client, ref, source, commit)
            self.memories.files.put(self.credential, key, found)
        return found

    async def _file_changes(
        self,
        ref: ProjectRef,
        source: GitSource,
        before: str | None,
        after: str | None,
        *,
        every: bool,
    ) -> list[tuple[str, str | None]]:
        """Changed files between two commits by path; ``every`` also returns unchanged ones."""
        if before == after and not every:
            return []
        new = await self._files(ref, source, after)
        try:
            old = await self._files(ref, source, before)
        except git.CommitGoneError:
            raise FullPassNeeded from None
        return [
            (path, new.get(path))
            for path in sorted(old.keys() | new.keys())
            if every or old.get(path) != new.get(path)
        ]

    # -- work items --------------------------------------------------------------------------

    def _remember(self, item: NormalizedExternalItem, document: Document) -> None:
        """The download that follows needs the same text again."""
        if len(document.text) <= MAX_REMEMBERED_TEXT:
            self.memories.texts.put(self.credential, item.provider_item_id, document.text)
        else:  # an older text must not be taken for this one
            self.memories.texts.pop(self.credential, item.provider_item_id)

    async def _work_step(self, project: Project, run: Run, page: Changes) -> None:
        ids = await work_items.changed_ids(
            self.client,
            project.ref,
            after=run["number"],
            since=parse_time(run["since"]),
            top=min(self.page_size, MAX_WORK_ITEMS_PER_PAGE),
        )
        if not ids:
            # A first run keeps the recycle bin as it was at its start: what was deleted since
            # then is left for the next delta, because a full pass cannot report a deletion.
            run["phase"] = "pulls" if run["first"] else "bin"
            return
        found = {item["id"]: item for item in await self._read_items(project.ref, ids)}
        for number in ids:
            document = None
            if number in found:
                document = await work_items.load_document(self.client, project.ref, found[number])
            item = None
            if document is not None:
                item = work_item(self.organization_id, project, found[number], document)
                self._remember(item, document)
            page.items.append((work_item_id(project.ref, number), item))
            run["number"] = number
            if self._page_is_full():
                break

    async def _read_items(self, ref: ProjectRef, ids: list[int]) -> list[dict[str, Any]]:
        rows = await self.client.read_work_items(ref, ids)
        if any(row.get("id") not in ids for row in rows):
            raise ConnectorContentError("Azure DevOps sent other work items than asked for")
        return rows

    async def _bin_step(self, project: Project, run: Run, page: Changes) -> None:
        """Work items deleted since the last run."""
        state = run["state"]
        if state["bin"] is not None:
            current = await work_items.deleted_ids(self.client, project.ref)
            if current is None:
                state["bin"] = None
            else:
                gone = sorted(set(current).difference(state["bin"]))[:MAX_DELETIONS_PER_PAGE]
                page.items += [(work_item_id(project.ref, number), None) for number in gone]
                state["bin"] = sorted({*gone, *set(current).intersection(state["bin"])})
                if state["bin"] != current:
                    return  # more in the next step
        run["phase"] = "pulls"

    # -- pull requests -----------------------------------------------------------------------

    async def _pulls_step(
        self, project: Project, known: dict[str, Any], run: Run, page: Changes
    ) -> None:
        repository = None
        if self.settings.include_pull_requests:
            repository = await self._next_source(project, run, kinds=("repo",))
        if repository is None:
            run["phase"] = "done"
            return
        old = (known.get("git") or {}).get(repository.key)
        every = run["every"] or old is None or old["name"] != repository.name
        stages = pulls.FULL if every else pulls.DELTA
        run.setdefault("stage", 0)
        run.setdefault("skip", 0)
        run["source"] = repository.key
        history = parse_time(run["state"]["history"])
        rows = await pulls.list_pull_requests(
            self.client,
            project.ref,
            repository.id,
            stage=stages[run["stage"]],
            history=history,
            since=parse_time(run["since"]),
            skip=run["skip"],
            top=min(self.page_size, MAX_PULLS_PER_PAGE),
        )
        for row in rows:
            run["skip"] += 1
            if parse_time(row.get("creationDate")) < history:
                continue
            document = await pulls.load_document(self.client, project.ref, repository.id, row)
            item = pull_request_item(self.organization_id, project, repository, row, document)
            self._remember(item, document)
            page.items.append((item.provider_item_id, item))
            if self._page_is_full():
                break
        if not rows:
            run["stage"], run["skip"] = run["stage"] + 1, 0
            if run["stage"] == len(stages):
                run["after"] = repository.key
                for name in ("source", "stage", "skip"):
                    del run[name]
