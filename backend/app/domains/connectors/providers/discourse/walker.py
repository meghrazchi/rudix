"""One walk over the topics of the chosen categories, in slices the engine can stop between.

Discourse has no list of changes, so every run walks the topic lists. The cursor keeps, per
topic, what the list showed, the hash of its text and its readers (``known``). A delta reads
only topics that look different, and reports a new set of readers without reading anything.

A cursor is ``{"phase", "site", "index", "page", "offset", "last", "read", "known", "seen"}``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.discourse.categories import Category, read_category
from app.domains.connectors.providers.discourse.client import (
    DiscourseClient,
    DiscourseNotFoundError,
)
from app.domains.connectors.providers.discourse.config import Settings
from app.domains.connectors.providers.discourse.normalizer import (
    is_shown,
    item_id,
    tag_names,
    topic_text,
)
from app.domains.connectors.providers.discourse.topics import open_topic, read_posts
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

PER_PAGE = 50
# A key has 60 requests a minute. A call starts no new topic after this many, and one topic
# takes at most 22, so a call always fits into one minute.
MAX_REQUESTS = 25
MAX_LISTS = 8
MAX_READS = 10
MAX_FOUND = 50
MAX_LIST_PAGES = 1900
MAX_ITEMS = 50_000
WALK, CONFIRM, DONE = "walk", "confirm", "done"

Cursor = dict[str, Any]


@dataclass(frozen=True)
class Found:
    row: dict[str, Any]
    category: Category
    text: str | None
    text_hash: str


def start(settings: Settings, known: dict[str, str]) -> Cursor:
    return {
        "phase": WALK,
        "site": settings.account.site,
        "index": 0,
        "page": 0,
        "offset": 0,
        "read": 0,
        "known": known,
        "seen": {},
    }


def _mark(row: dict[str, Any], category: Category) -> str:
    names = (
        "title",
        "posts_count",
        "highest_post_number",
        "bumped_at",
        "last_posted_at",
        "closed",
        "archived",
    )
    parts = [row.get(name) for name in names]
    parts += [tag_names(row), category.number, category.name]
    return hash_text(json.dumps(parts, default=str))[:16]


def _listed(row: dict[str, Any], category: int) -> bool:
    return (
        row.get("category_id") == category
        and row.get("visible") is not False
        and row.get("archetype") in (None, "regular")
    )


async def _list(
    client: DiscourseClient, category: int, page: int
) -> tuple[list[dict[str, Any]], bool] | None:
    """One page of a category, oldest first; None when the category refuses the list."""
    params: list[tuple[str, str | int]] = [
        ("category", category),
        ("no_subcategories", "true"),
        ("order", "created"),
        ("ascending", "true"),
        ("page", page),
        ("per_page", PER_PAGE),
    ]
    try:
        data = await client.get("/latest.json", params)
    except (ConnectorContentError, ConnectorPermissionError):
        return None
    listing = data.get("topic_list")
    rows = listing.get("topics") if isinstance(listing, dict) else None
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and type(row.get("id")) is int for row in rows
    ):
        # Leaving a broken row out would look like a removed topic.
        raise ConnectorProviderUnavailableError("The Discourse answer is not a list of topics.")
    assert isinstance(listing, dict)
    more = bool(listing.get("more_topics_url"))
    if more and page >= MAX_LIST_PAGES:
        raise ConnectorProviderUnavailableError("A Discourse category has too many pages.")
    return rows, more


async def _read(
    client: DiscourseClient, category: Category, row: dict[str, Any], prior: list[str] | None
) -> tuple[Found | None, str | None]:
    """What to report, and what to keep in ``seen``."""
    try:
        topic = await open_topic(client, row["id"])
        if topic is None or topic.category != category.number:
            return None, None
        posts = await read_posts(client, topic)
    except (ConnectorContentError, ConnectorPermissionError):
        if prior is None:
            return None, None
        # Unreadable for now: the stored text stays, with today's readers, and is read again.
        kept = f"|{prior[1]}|{category.access.digest()[:16]}"
        return Found(row, category, None, prior[1]), kept
    if not posts and not topic.truncated:
        return None, None
    text = topic_text(topic.row, row["id"], category.name, posts, truncated=topic.truncated)
    digest = hash_text(text)
    kept = f"{_mark(row, category)}|{digest}|{category.access.digest()[:16]}"
    return Found(row, category, text, digest), kept


async def walk(
    client: DiscourseClient, settings: Settings, state: Cursor, page_size: int
) -> tuple[list[Found], Cursor]:
    """Lists until something was found, the share of this call is used, or all is listed."""
    state = {**state, "seen": dict(state["seen"])}
    known: dict[str, str] = state["known"]
    seen: dict[str, str] = state["seen"]
    budget = max(1, min(page_size, MAX_READS))
    found: list[Found] = []
    categories: dict[int, Category | None] = {}
    reads = 0
    lists = 0

    def room() -> bool:
        return reads < budget and len(found) < MAX_FOUND and client.requests < MAX_REQUESTS

    while state["index"] < len(settings.categories) and not found and room() and lists < MAX_LISTS:
        number = settings.categories[state["index"]]
        if number not in categories:
            categories[number] = await read_category(client, settings.account, number)
        category = categories[number]
        lists += 1
        page, offset = state["page"], state["offset"]
        listed = None if category is None else await _list(client, number, page)
        if category is None or listed is None:
            state.update(index=state["index"] + 1, page=0, offset=0, last=[])
            continue
        state["read"] += 1
        rows, more = listed
        ids = [row["id"] for row in rows]
        if page > 0 and offset == 0 and ids and ids == state.get("last"):
            raise ConnectorProviderUnavailableError("Discourse repeats a page of topics.")
        position = offset
        while position < len(rows) and room():
            row = rows[position]
            position += 1
            key = item_id(settings.account, row["id"])
            if key in seen or not _listed(row, number):
                continue
            prior = known[key].split("|") if key in known else None
            if prior is not None and prior[0] == _mark(row, category):
                acl = category.access.digest()[:16]
                seen[key] = f"{prior[0]}|{prior[1]}|{acl}"
                if prior[2] != acl:
                    found.append(Found(row, category, None, prior[1]))
                continue
            reads += 1
            entry, kept = await _read(client, category, row, prior)
            if entry is not None and kept is not None:
                seen[key] = kept
                found.append(entry)
        if len(seen) > MAX_ITEMS:
            raise ConnectorProviderUnavailableError("The forum has more topics than supported.")
        if position < len(rows):
            state["offset"] = position
        elif more:
            state.update(page=page + 1, offset=0, last=ids)
        else:
            state.update(index=state["index"] + 1, page=0, offset=0, last=[])
    if state["index"] >= len(settings.categories) and not state["read"]:
        raise ConnectorPermissionError(
            "None of the chosen Discourse categories can be read. Choose them again."
        )
    return found, state


async def still_there(client: DiscourseClient, settings: Settings, key: str) -> bool:
    """Whether a known topic still belongs to what is synced. Raises when unclear."""
    site, _, number = key.partition(":")
    if site != settings.account.site or not number.isdecimal():
        return False
    try:
        topic = await open_topic(client, int(number))
    except DiscourseNotFoundError:
        return False
    if topic is None or topic.category not in settings.categories:
        return False
    if topic.truncated or any(is_shown(post) for post in topic.first):
        return True
    # None of the first posts is for readers any more; the later ones decide.
    return bool(await read_posts(client, topic))
