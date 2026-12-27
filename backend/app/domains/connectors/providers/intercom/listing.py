"""One page of a pass over the workspace, for full passes and deltas alike.

Intercom has no change list for articles, so every run lists all of them; the engine skips what
did not change. The phases of a cursor:

- ``articles``: help center articles, published ones only;
- ``published``: ids of the published internal articles. The list of internal articles does not
  say which are published, the content search does;
- ``internal``: internal articles whose id is among them;
- ``conversations``: search by update time, oldest first;
- ``missing`` (delta): articles that were known and not listed are read by id;
- ``deleted`` (delta): conversations deleted since the last run;
- ``done``: starts the next delta.

``known`` and ``seen`` hold article ids, ``workspace`` the workspace they belong to.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.intercom.access import (
    article_access,
    conversation_access,
    live_addresses,
    teammates_only,
)
from app.domains.connectors.providers.intercom.client import (
    IntercomBadRequestError,
    IntercomClient,
    IntercomForbiddenError,
    IntercomNotFoundError,
    next_cursor,
    records,
    total_pages,
)
from app.domains.connectors.providers.intercom.config import Settings
from app.domains.connectors.providers.intercom.normalizer import (
    ARTICLE,
    CONVERSATION,
    INTERNAL,
    MESSAGE_PARTS,
    Scope,
    item_of,
    moment,
    record_id,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

ARTICLES_PER_PAGE = 50
# Each conversation costs one more request.
CONVERSATIONS_PER_PAGE = 20
SEARCH_PAGE_SIZE = 50
# The content search shows no more than this many results.
MAX_INTERNAL_ARTICLES = 10_000
# Their ids are part of every cursor.
MAX_ARTICLES = 20_000
SEARCH_PAGES_PER_CALL = 10
DELETED_PER_PAGE = 60
MAX_MISSING_CHECKS = 50
MAX_SEARCH_RESTARTS = 3
# How much longer a numbered list may get while it is read.
MAX_GROWTH_PAGES = 20
# The search may lag behind changes; repeats have the same hash and cost little.
OVERLAP = timedelta(minutes=15)

Cursor = dict[str, Any]
_KEPT = ("started_at", "workspace", "since", "known", "seen", "published")


@dataclass
class Step:
    state: Cursor
    items: list[NormalizedExternalItem] = field(default_factory=list)
    gone: list[str] = field(default_factory=list)
    full_pass_needed: bool = False


def conversation_in_scope(record: dict[str, Any], settings: Settings, now: datetime) -> bool:
    updated = moment(record.get("updated_at"))
    return record.get("state") == "closed" and updated >= now - settings.history


async def live_help_centers(client: IntercomClient) -> tuple[str, ...]:
    data = await client.get("/help_center/help_centers")
    return live_addresses(records(data, "data"))


async def read_conversation(client: IntercomClient, number: int) -> dict[str, Any]:
    """With its latest 500 messages. Asking for these kinds only keeps notes at Intercom."""
    params = {"include_part_types": ",".join(MESSAGE_PARTS)}
    return await client.get(f"/conversations/{number}", params)


async def _published_page(client: IntercomClient, page: int) -> tuple[list[int], bool]:
    if page * SEARCH_PAGE_SIZE > MAX_INTERNAL_ARTICLES:
        raise ConnectorPermissionError(
            "Intercom has more internal articles than can be listed. Switch them off to sync the rest"
        )
    data = await client.get(
        "/content/search",
        {
            "content_types": "internal_article",
            "states": "published",
            "page": page,
            "per_page": SEARCH_PAGE_SIZE,
        },
    )
    # Checked again: a filter that Intercom ignored must not let drafts through as articles.
    rows = [row for row in records(data, "data") if row.get("type") == "internal_article"]
    return [record_id(row) for row in rows], page < total_pages(data, page)


async def published_internal_ids(client: IntercomClient) -> set[int]:
    found: set[int] = set()
    page, more = 1, True
    while more:
        ids, more = await _published_page(client, page)
        found.update(ids)
        page += 1
    return found


async def find_gone(
    client: IntercomClient, settings: Settings, item_ids: Collection[str]
) -> set[str]:
    """Which items are deleted, not published any more, or not chosen any more."""
    gone: set[str] = set()
    still_there: list[str] = []
    for item_id in item_ids:
        kind, _, number = item_id.partition(":")
        try:
            if kind == ARTICLE and settings.articles:
                article = await client.get(f"/articles/{int(number)}")
                there = article.get("state") == "published"
            elif kind == INTERNAL and settings.internal:
                await client.get(f"/internal_articles/{int(number)}")
                there = True
                still_there.append(item_id)
            elif kind == CONVERSATION and settings.conversations:
                record = await client.get(f"/conversations/{int(number)}")
                there = conversation_in_scope(record, settings, datetime.now(UTC))
            else:
                there = False
        except IntercomNotFoundError:
            there = False
        except ConnectorContentError:
            continue  # refused or too large, so it is there
        except IntercomForbiddenError:
            # The connected teammate lost this conversation; anything else is unclear.
            if kind != CONVERSATION:
                raise
            there = False
        if not there:
            gone.add(item_id)
    if still_there:
        published = await published_internal_ids(client)
        gone.update(i for i in still_there if int(i.partition(":")[2]) not in published)
    return gone


class Listing:
    def __init__(
        self, client: IntercomClient, settings: Settings, scope: Scope, page_size: int
    ) -> None:
        self._client = client
        self._settings = settings
        self._scope = scope
        self._page_size = max(1, page_size)

    def begin(self, workspace: str, previous: Cursor | None = None) -> Cursor:
        """The first cursor of a full pass, or of a delta after ``previous``."""
        now = datetime.now(UTC)
        state: Cursor = {
            "phase": "",
            "started_at": now.isoformat(),
            "workspace": workspace,
            "known": [],
            "seen": [],
        }
        if previous is not None:
            since = datetime.fromisoformat(previous["started_at"]) - OVERLAP
            state |= {"known": list(previous["known"]), "since": since.isoformat()}
        return self._next(state)

    async def step(self, state: Cursor) -> Step:
        """One page of the phase the cursor is in."""
        phase = state["phase"]
        read = {
            "articles": self._articles,
            "published": self._published,
            "internal": self._internal,
            "conversations": self._conversations,
            "missing": self._missing,
            "deleted": self._deleted,
        }.get(phase)
        if read is None:
            raise ConnectorProviderUnavailableError("The Intercom sync position is not readable")
        if not dict(self._phases(state))[phase]:
            return Step(self._next(state))  # switched off while the run was waiting
        return await read(state)

    def _phases(self, state: Cursor) -> list[tuple[str, bool]]:
        """All phases in their order, and whether this pass needs them."""
        chosen, is_delta = self._settings, "since" in state
        return [
            ("articles", chosen.articles),
            ("published", chosen.internal),
            ("internal", chosen.internal and state["phase"] in ("published", "internal")),
            ("conversations", chosen.conversations),
            ("missing", is_delta),
            ("deleted", is_delta and chosen.conversations),
        ]

    def _next(self, state: Cursor) -> Cursor:
        """The start of the next phase that is needed."""
        phases = self._phases(state)
        at = [name for name, _ in phases].index(state["phase"]) + 1 if state["phase"] else 0
        for name, needed in phases[at:]:
            if needed:
                return {**{key: state[key] for key in _KEPT if key in state}, "phase": name}
        return {
            "phase": "done",
            "started_at": state["started_at"],
            "workspace": state["workspace"],
            "known": state["seen"],
        }

    async def _list(
        self, path: str, key: str, state: Cursor, per_page: int, **more_params: str
    ) -> tuple[list[dict[str, Any]], bool]:
        """A numbered page. The size stays the same for the whole list, or pages would shift."""
        page = state.get("page", 1)
        size = state.get("per_page", per_page)
        data = await self._client.get(path, {"page": page, "per_page": size, **more_params})
        rows, total = records(data, key), total_pages(data, page)
        first_total = state.get("first_total", total)
        if page > first_total + MAX_GROWTH_PAGES:
            raise ConnectorProviderUnavailableError("The Intercom list has no end")
        state |= {"page": page + 1, "per_page": size, "first_total": first_total}
        return rows, page < total

    async def _articles(self, state: Cursor) -> Step:
        state = dict(state)
        size = min(self._page_size, ARTICLES_PER_PAGE)
        rows, more = await self._list("/articles", "data", state, size)
        rows = [row for row in rows if row.get("state") == "published"]
        live = await live_help_centers(self._client) if rows else ()
        items = [item_of(self._scope, ARTICLE, r, article_access(r, live)) for r in rows]
        return self._listed(state, items, more)

    async def _published(self, state: Cursor) -> Step:
        page, more = state.get("page", 1), True
        found = set(state.get("published", []))
        for _ in range(SEARCH_PAGES_PER_CALL):
            ids, more = await _published_page(self._client, page)
            found.update(ids)
            page += 1
            if not more:
                break
        state = {**state, "published": sorted(found), "page": page}
        return Step(state if more else self._next(state))

    async def _internal(self, state: Cursor) -> Step:
        state = dict(state)
        size = min(self._page_size, ARTICLES_PER_PAGE)
        rows, more = await self._list("/internal_articles", "data", state, size)
        published = set(state["published"])
        rows = [row for row in rows if record_id(row) in published]
        items = [item_of(self._scope, INTERNAL, row, teammates_only()) for row in rows]
        step = self._listed(state, items, more)
        if not more:
            step.state.pop("published", None)
        return step

    def _listed(self, state: Cursor, items: list[NormalizedExternalItem], more: bool) -> Step:
        state["seen"] = sorted({*state["seen"], *(item.provider_item_id for item in items)})
        if len(state["seen"]) > MAX_ARTICLES:
            raise ConnectorPermissionError("Intercom has more articles than can be synced")
        return Step(state if more else self._next(state), items)

    async def _conversations(self, state: Cursor) -> Step:
        """A full pass asks for closed conversations; a delta for all that changed, because one
        that was opened again leaves."""
        is_delta = "since" in state
        started = datetime.fromisoformat(state["started_at"])
        after = datetime.fromisoformat(state["since"]) if is_delta else None
        rows, state, finished = await self._search(
            state, after or started - self._settings.history, closed_only=not is_delta
        )
        items, gone = [], []
        for row in rows:
            number, is_complete = record_id(row), True
            try:
                record = (
                    await read_conversation(self._client, number)
                    if row.get("state") == "closed"
                    else row
                )
            except (IntercomNotFoundError, IntercomForbiddenError):
                record = {}
            except ConnectorContentError:
                # Refused or too large, but there: it stays known by what the search told.
                record, is_complete = row, False
            if conversation_in_scope(record, self._settings, started):
                access = conversation_access(record)
                items.append(
                    item_of(self._scope, CONVERSATION, record, access, is_complete=is_complete)
                )
            elif is_delta:
                gone.append(f"{CONVERSATION}:{number}")
        return Step(self._next(state) if finished else state, items, gone)

    async def _search(
        self, state: Cursor, after: datetime, *, closed_only: bool
    ) -> tuple[list[dict[str, Any]], Cursor, bool]:
        """One page of the search. A rejected cursor starts the same search again."""
        filters = [{"field": "updated_at", "operator": ">", "value": int(after.timestamp())}]
        if closed_only:
            filters.append({"field": "state", "operator": "=", "value": "closed"})
        cursor = state.get("after")
        pagination = {"per_page": min(self._page_size, CONVERSATIONS_PER_PAGE)}
        try:
            data = await self._client.search_conversations(
                {
                    "query": {"operator": "AND", "value": filters},
                    "sort": {"field": "updated_at", "order": "ascending"},
                    "pagination": {**pagination, "starting_after": cursor}
                    if cursor
                    else pagination,
                }
            )
        except IntercomBadRequestError:
            restarts = state.get("restarts", 0) + 1
            if not cursor or restarts > MAX_SEARCH_RESTARTS:
                raise
            return [], {**state, "after": None, "restarts": restarts}, False
        following = next_cursor(data, cursor)
        return records(data, "conversations"), {**state, "after": following}, following is None

    async def _missing(self, state: Cursor) -> Step:
        """An article can slip through while the pages shift, so each missing one is read."""
        missing = sorted(set(state["known"]) - set(state["seen"]))
        if len(missing) > MAX_MISSING_CHECKS or is_too_much_missing(
            len(missing), len(state["known"])
        ):
            return Step(state, full_pass_needed=True)
        gone = await find_gone(self._client, self._settings, missing)
        seen = sorted({*state["seen"], *(set(missing) - gone)})
        return Step(self._next({**state, "seen": seen}), gone=sorted(gone))

    async def _deleted(self, state: Cursor) -> Step:
        """Deleted conversations, newest first, back to the last run."""
        state = dict(state)
        path = "/conversations/deleted"
        rows, more = await self._list(path, "conversations", state, DELETED_PER_PAGE, order="desc")
        since = datetime.fromisoformat(state["since"])
        recent = [row for row in rows if moment(row.get("deleted_at")) >= since]
        gone = [f"{CONVERSATION}:{record_id(row)}" for row in recent]
        reached = len(recent) < len(rows)
        return Step(state if more and not reached else self._next(state), gone=gone)
