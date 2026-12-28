"""One pass over everything that is chosen, a few requests at a time.

The Docs API has no list of changes, so every run lists everything. A full pass and a delta
return every listed item; a delta then asks about each known item that was not listed.

A collection or inbox whose list Help Scout refuses (403, 404) is noted in ``refused``: its
items lose their readers by being removed. Temporary errors end the page and remove nothing.

The cursor is ``{"phase", "company", "since", "queue", "closed", "shut", "refused", "before",
"known", "gone", "empty", "last"}``. ``before`` and ``known`` map an item to its collection
(``c:<id>``) or inbox (``i:<id>``). A task of the queue is a list with its kind first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.help_scout.access import article_access, inbox_access
from app.domains.connectors.providers.help_scout.client import (
    CLOSED,
    HelpScoutClient,
    HelpScoutTooLargeError,
    count_of,
    listed,
)
from app.domains.connectors.providers.help_scout.config import Settings
from app.domains.connectors.providers.help_scout.conversations import (
    conversation_page,
    history_start,
    is_too_old,
    is_wanted,
    read_conversation,
)
from app.domains.connectors.providers.help_scout.docs import (
    article_mode,
    is_id,
    is_public_category,
    openness,
    read_article,
)
from app.domains.connectors.providers.help_scout.normalizer import (
    ARTICLE,
    CONVERSATION,
    Scope,
    article_item,
    conversation_item,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# A page ends after this many requests, also without an item: one call has a time limit.
ENOUGH_REQUESTS = 15
ARTICLE_PAGE = 100
CHECKS_PER_PAGE = 10
MAX_ITEMS = 50_000
MAX_PAGES = 500
MAX_EMPTY_PAGES = 5
# Twenty pages of categories are a thousand; more cannot be checked in one call.
MAX_CATEGORY_PAGES = 20

Cursor = dict[str, Any]


@dataclass
class Found:
    items: list[NormalizedExternalItem] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)


def first_state(settings: Settings, company: str, before: dict[str, str]) -> Cursor:
    queue: list[list[Any]] = [["collections", 1]] if settings.docs else []
    queue += [["inbox", inbox_id, None] for inbox_id in settings.inboxes]
    return {
        "phase": "walk",
        "company": company,
        "since": history_start(settings),
        "queue": queue,
        "closed": [],
        "shut": [],
        "refused": [],
        "before": before,
        "known": {},
        "gone": [],
        "empty": 0,
        "last": [],
    }


def done(state: Cursor) -> Cursor:
    return {"phase": "done", "company": state["company"], "known": state["known"]}


async def _is_refused(
    client: HelpScoutClient, container: str, since: str, probes: dict[str, bool]
) -> bool:
    """Whether Help Scout refuses the list of a collection or inbox."""
    if container not in probes:
        kind, _, number = container.partition(":")
        try:
            if kind == "c":
                params: dict[str, str | int] = {"page": 1, "pageSize": 1, "status": "published"}
                await client.docs(f"/v1/collections/{number}/articles", params)
            else:
                await conversation_page(client, int(number), since, None)
            probes[container] = False
        except CLOSED:
            probes[container] = True
        except ConnectorContentError:
            probes[container] = False
    return probes[container]


async def is_gone(
    client: HelpScoutClient,
    item_id: str,
    settings: Settings,
    since: str,
    probes: dict[str, bool],
) -> bool:
    """Whether a known item that was not listed may be removed: deleted, not wanted, or
    not readable any more, itself or its whole collection or inbox. An unclear answer
    keeps it. ``probes`` remembers the lists asked during one call."""
    kind, _, number = item_id.partition(":")
    try:
        if kind == ARTICLE and is_id(number):
            article = await read_article(client, number) if settings.docs else None
            if article is None:
                return True
            collection = article.get("collectionId")
            return is_id(collection) and await _is_refused(client, f"c:{collection}", since, probes)
        if kind == CONVERSATION and number.isascii() and number.isdigit():
            if not settings.inboxes:
                return True
            read = await read_conversation(client, int(number), settings)
            if read is None or is_too_old(read[0], since):
                return True
            return await _is_refused(client, f"i:{read[1]}", since, probes)
    except CLOSED:
        return True
    except ConnectorContentError:
        return False
    return True


class Walk:
    def __init__(
        self,
        client: HelpScoutClient,
        settings: Settings,
        scope: Scope,
        state: Cursor,
        size: int,
        memory: ScopedMemory[frozenset[str]],
    ) -> None:
        self.client = client
        self.settings = settings
        self.scope = scope
        self.state = state
        self.size = size
        self.memory = memory
        self.found = Found()

    async def step(self) -> Found:
        """Lists until there is something to report, the pass is over, or enough was asked."""
        queue = self.state["queue"]
        start = self.client.requests
        while queue and not self.found.items and self.client.requests - start < ENOUGH_REQUESTS:
            kind, *values = queue.pop(0)
            if kind == "collections":
                await self._collections(*values)
            elif kind == "collection":
                await self._collection(*values)
            elif kind == "category":
                await self._category(*values)
            elif kind == "articles":
                await self._articles(*values)
            else:
                await self._inbox(*values)
        return self.found

    async def _collections(self, page: int) -> None:
        try:
            data = await self.client.docs("/v1/collections", {"page": page})
        except ConnectorContentError as exc:
            raise ConnectorPermissionError(
                "Help Scout does not let this key list Docs collections."
            ) from exc
        rows, pages = listed(data, "collections")
        tasks: list[list[Any]] = []
        for row in rows:
            if not is_id(row.get("id")):
                raise ConnectorProviderUnavailableError("A Help Scout collection has no id.")
            names = ("id", "siteId", "visibility", "createdBy", "updatedBy")
            tasks.append(["collection", {name: row.get(name) for name in names}])
        if page < pages:
            tasks.append(["collections", _following(page)])
        self.state["queue"][:0] = tasks

    async def _collection(self, collection: dict[str, Any]) -> None:
        found = await openness(self.client, collection, self.memory)
        number = collection["id"]
        tasks: list[list[Any]] = []
        if found.mode == "public":
            try:
                tasks = [["category", number, row, 0, 0] for row in await self._categories(number)]
            except ConnectorContentError:
                self.state["shut"].append(number)
        size = max(1, min(self.size, ARTICLE_PAGE))
        tasks.append(["articles", number, 1, found.mode, found.closed, size])
        self.state["queue"][:0] = tasks

    async def _categories(self, collection_id: str) -> list[str]:
        """All of them: a category that was missed could be one that is not public."""
        ids: list[str] = []
        count: int | None = 0
        page, pages = 1, 1
        while page <= pages:
            path = f"/v1/collections/{collection_id}/categories"
            data = await self.client.docs(path, {"page": page})
            rows, pages = listed(data, "categories")
            count = count_of(data, "categories")
            if pages > MAX_CATEGORY_PAGES or not all(is_id(row.get("id")) for row in rows):
                raise ConnectorContentError("The Help Scout categories cannot be checked.")
            ids += [row["id"] for row in rows]
            page += 1
        if pages > 1 and len(set(ids)) != count:
            raise ConnectorContentError("The Help Scout categories changed meanwhile.")
        return ids

    async def _category(
        self, collection_id: str, category_id: str, page: int, count: int | None
    ) -> None:
        """Notes the articles of a category that is not public. ``page`` 0 asks which it is.
        ``count``: how many articles it had on the page before. When that changes, one of them
        can have moved to a page that was read already, and the collection is closed."""
        if page == 0:
            try:
                if await is_public_category(self.client, category_id):
                    return
            except ConnectorContentError:
                pass  # not known, so its articles are closed
            page = 1
        try:
            data = await self.client.docs(
                f"/v1/categories/{category_id}/articles",
                {
                    "page": page,
                    "pageSize": ARTICLE_PAGE,
                    "status": "published",
                    "sort": "createdAt",
                    "order": "asc",
                },
            )
        except ConnectorContentError:
            self.state["shut"].append(collection_id)
            return
        rows, pages = listed(data, "articles")
        total = count_of(data, "articles")
        unclear = total is None if page == 1 else total != count
        if (pages > 1 and unclear) or not all(is_id(row.get("id")) for row in rows):
            self.state["shut"].append(collection_id)
            return
        self.state["closed"] += [row["id"] for row in rows]
        if page < pages:
            self.state["queue"].insert(
                0, ["category", collection_id, category_id, _following(page), total]
            )

    async def _articles(
        self, collection_id: str, page: int, mode: str, closed: str, size: int
    ) -> None:
        params: dict[str, str | int] = {
            "page": page,
            "pageSize": size,
            "status": "published",
            "sort": "createdAt",
            "order": "asc",
        }
        try:
            data = await self.client.docs(f"/v1/collections/{collection_id}/articles", params)
        except HelpScoutTooLargeError:
            if size > 1:
                # Smaller pages move the borders, so the collection is read from the start.
                task = ["articles", collection_id, 1, mode, closed, size // 10 or 1]
                self.state["queue"].insert(0, task)
            return
        except CLOSED:
            self.state["refused"].append(f"c:{collection_id}")
            return
        except ConnectorContentError:
            return  # what was not listed is asked about by id before it is removed
        rows, pages = listed(data, "articles")
        if collection_id in self.state["shut"]:
            mode = closed
        hidden = set(self.state["closed"])
        for row in rows:
            if not is_id(row.get("id")):
                raise ConnectorProviderUnavailableError("A Help Scout article has no id.")
            if row.get("status") != "published":
                continue
            as_mode = closed if row["id"] in hidden else mode
            access = article_access(as_mode, self.state["company"])  # type: ignore[arg-type]
            self._report(article_item(self.scope, row, access), f"c:{collection_id}")
        if page < pages:
            self._go_on(rows)
            task = ["articles", collection_id, _following(page), mode, closed, size]
            self.state["queue"].insert(0, task)

    async def _inbox(self, inbox_id: int, cursor: str | None) -> None:
        try:
            rows, following = await conversation_page(
                self.client, inbox_id, self.state["since"], cursor
            )
        except CLOSED:
            self.state["refused"].append(f"i:{inbox_id}")
            return
        except ConnectorContentError:
            return
        access = inbox_access(inbox_id, self.state["company"])
        for row in rows:
            if is_wanted(row) and row.get("mailboxId") == inbox_id:
                item = conversation_item(self.scope, row, access, notes=self.settings.notes)
                self._report(item, f"i:{inbox_id}")
        if following:
            self._go_on(rows)
            self.state["queue"].insert(0, ["inbox", inbox_id, following])

    def _report(self, item: NormalizedExternalItem, container: str) -> None:
        self.found.items.append(item)
        self.state["known"][item.provider_item_id] = container
        if len(self.state["known"]) > MAX_ITEMS:
            raise ConnectorProviderUnavailableError("Help Scout has more items than supported.")

    def _go_on(self, rows: list[dict[str, Any]]) -> None:
        """A list that stays empty or gives the same page again must not be followed for ever."""
        ids = [row.get("id") for row in rows]
        stuck = not ids or ids == self.state["last"]
        self.state["last"] = ids
        self.state["empty"] = self.state["empty"] + 1 if stuck else 0
        if self.state["empty"] > MAX_EMPTY_PAGES:
            raise ConnectorProviderUnavailableError("A Help Scout list does not come to an end.")

    async def confirm(self) -> Found:
        """Asks about some of the items a delta did not list."""
        batch = self.state["gone"][:CHECKS_PER_PAGE]
        self.state["gone"] = self.state["gone"][CHECKS_PER_PAGE:]
        probes: dict[str, bool] = {}
        since = self.state["since"]
        for item_id, container in batch:
            if await is_gone(self.client, item_id, self.settings, since, probes):
                self.found.gone.append(item_id)
            else:
                self.state["known"][item_id] = container
                await self._report_again(item_id)
        return self.found

    async def _report_again(self, item_id: str) -> None:
        """An item that is there although no list shows it gets the readers of today."""
        kind, _, number = item_id.partition(":")
        company = self.state["company"]
        try:
            if kind == ARTICLE:
                article = await read_article(self.client, number)
                if article is not None:
                    access = article_access(
                        await article_mode(self.client, article, self.memory), company
                    )
                    item = article_item(self.scope, article, access)
                    self._report(item, f"c:{article['collectionId']}")
            elif read := await read_conversation(self.client, int(number), self.settings):
                row, inbox_id = read
                access = inbox_access(inbox_id, company)
                item = conversation_item(self.scope, row, access, notes=self.settings.notes)
                self._report(item, f"i:{inbox_id}")
        except ConnectorContentError:
            pass  # not clear: it stays as it is


def _following(page: int) -> int:
    if page >= MAX_PAGES:
        raise ConnectorProviderUnavailableError("A Help Scout list has too many pages.")
    return page + 1
