"""One pass over everything that is chosen, a few requests at a time.

Front has no list of changes for articles, and none that names what left a shared inbox, so
every run lists everything. A full pass returns every item; a delta returns the items whose
mark differs from the one in the cursor, and then asks about each item that was not listed.

The cursor is ``{"phase", "company", "full", "queue", "before", "known", "gone"}``; a task of
the queue is ``[kind, id, page token]``.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.front.access import conversation_access
from app.domains.connectors.providers.front.client import FrontClient, FrontNotFoundError
from app.domains.connectors.providers.front.config import Settings
from app.domains.connectors.providers.front.normalizer import (
    Scope,
    article_item,
    conversation_item,
)
from app.domains.connectors.providers.front.records import (
    STATUS_PARAMS,
    is_wanted,
    read_access,
    read_base,
    shared_inboxes,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

# Requests of one page while nothing to report is found.
MAX_STEPS = 5
# After this many requests a page ends also without an item. Front allows 120 a minute, and a
# page that needs more would start over after every pause and never be done.
ENOUGH_REQUESTS = 30
# Every item of a page takes a request of its own (an article for its title and status, a
# conversation for its inboxes), so a page stays small.
ITEM_PAGE = 25
CHECKS_PER_PAGE = 10
MAX_ITEMS = 50_000

Cursor = dict[str, Any]


@dataclass
class Found:
    items: list[NormalizedExternalItem] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)


def first_state(settings: Settings, company: str, before: dict[str, str] | None) -> Cursor:
    """``before`` is None for a full pass."""
    queue: list[list[str | None]] = [["bases", None, None]] if settings.knowledge_base else []
    queue += [["inbox", inbox_id, None] for inbox_id in settings.inboxes]
    return {
        "phase": "walk",
        "company": company,
        "full": before is None,
        "queue": queue,
        "before": before or {},
        "known": {},
        "gone": [],
    }


def done(state: Cursor) -> Cursor:
    return {"phase": "done", "company": state["company"], "known": state["known"]}


def mark(value: object, access: ItemAccess) -> str:
    return hashlib.sha256(f"{value}|{access.digest()}".encode()).hexdigest()[:16]


class Walk:
    def __init__(
        self, client: FrontClient, settings: Settings, scope: Scope, state: Cursor, size: int
    ) -> None:
        self.client = client
        self.settings = settings
        self.scope = scope
        self.state = state
        self.size = size
        self.found = Found()

    async def step(self) -> Found:
        """Lists until there is something to report, the pass is over, or enough was asked."""
        queue = self.state["queue"]
        for _ in range(MAX_STEPS):
            if not queue or self.found.items or self.client.requests >= ENOUGH_REQUESTS:
                break
            kind, key, token = queue.pop(0)
            if kind == "bases":
                await self._bases()
            elif kind == "articles":
                await self._articles(key, token)
            else:
                await self._inbox(key, token)
        if len(self.state["known"]) > MAX_ITEMS:
            raise ConnectorProviderUnavailableError("Front has more items than supported.")
        return self.found

    async def _bases(self) -> None:
        rows = await self.client.every("/knowledge_bases", "knb_", limit=None)
        self.state["queue"][:0] = [["articles", row["id"], None] for row in rows]

    async def _articles(self, base_id: str, token: str | None) -> None:
        base = await read_base(self.client, base_id)
        if base is None:
            return
        rows, following = await self.client.page(
            f"/knowledge_bases/{base_id}/articles",
            "kba_",
            token,
            limit=min(self.size, ITEM_PAGE),
        )
        if following:
            self.state["queue"].insert(0, ["articles", base_id, following])
        for row in rows:
            item_id = f"article:{row['id']}"
            access = base.access(row, self.settings)
            updated = row.get("updated_at")
            signature = mark(updated, access)
            earlier = self.state["before"].get(item_id)
            if updated is not None and earlier == signature:
                self.state["known"][item_id] = signature
                continue
            try:
                article = await self.client.get(f"/knowledge_base_articles/{row['id']}/content")
            except FrontNotFoundError:
                continue
            except ConnectorContentError:
                # Too large to read: what is stored stays.
                if earlier:
                    self.state["known"][item_id] = earlier
                continue
            if article.get("status") != "published":
                continue
            item = article_item(self.scope, row["id"], article, access)
            if updated is None:
                signature = mark(item.content_hash, access)
            self._report(item, signature)

    async def _inbox(self, inbox_id: str, token: str | None) -> None:
        try:
            inbox = await self.client.get(f"/inboxes/{inbox_id}")
        except FrontNotFoundError:
            return
        if inbox.get("is_private") is not False:
            # An individual inbox is never listed, whatever was chosen.
            return
        rows, following = await self.client.page(
            f"/inboxes/{inbox_id}/conversations",
            "cnv_",
            token,
            limit=min(self.size, ITEM_PAGE),
            params=STATUS_PARAMS,
        )
        if following:
            self.state["queue"].insert(0, ["inbox", inbox_id, following])
        access = conversation_access([inbox_id])
        for row in rows:
            item_id = f"conversation:{row['id']}"
            # In a second inbox: the first one decides who reads it, so that it stays stable.
            if item_id in self.state["known"] or not is_wanted(row, self.settings):
                continue
            item = conversation_item(self.scope, row, access, comments=self.settings.comments)
            signature = mark(item.content_hash, access)
            if self.state["full"] or self.state["before"].get(item_id) != signature:
                # Not even its subject is taken when it is also in an individual inbox.
                try:
                    inboxes = await shared_inboxes(self.client, row["id"])
                except FrontNotFoundError:
                    continue
                if inboxes is None or inbox_id not in inboxes:
                    continue
            self._report(item, signature)

    def _report(self, item: NormalizedExternalItem, signature: str) -> None:
        item_id = item.provider_item_id
        if self.state["full"] or self.state["before"].get(item_id) != signature:
            self.found.items.append(item)
        self.state["known"][item_id] = signature

    async def confirm(self) -> Found:
        """Asks about some of the items a delta did not list."""
        batch = self.state["gone"][:CHECKS_PER_PAGE]
        self.state["gone"] = self.state["gone"][CHECKS_PER_PAGE:]
        for item_id in batch:
            kind, _, number = item_id.partition(":")
            try:
                access = await read_access(self.client, kind, number, self.settings)
            except ConnectorContentError:
                self.state["known"][item_id] = self.state["before"][item_id]
                continue
            if access is None:
                self.found.gone.append(item_id)
            else:
                # Still there: the list moved while it was read. The next run compares again.
                self.state["known"][item_id] = self.state["before"][item_id]
        return self.found
