"""One walk over the topics of the chosen categories, in slices the engine can stop between.

Discourse has no list of changes, so every run walks the topic lists. The cursor keeps, per
topic, what the list showed, the hash of its text and its readers (``known``). A delta reads
only topics that look different, and reports a new set of readers without reading anything.

A category that the forum refuses (403, 404) is noted in ``refused``: its topics lose their
readers by being removed. A delta ends by asking for some topics by id (``recheck``): those the
lists did not show, and in turn a share of the others, because an edited or hidden post changes
nothing in a list.

A cursor is ``{"phase", "site", "chosen", "index", "page", "offset", "last", "read", "known",
"seen", "refused", "reviewed"}``. ``known`` holds ``look|text hash|readers|category``.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.discourse.categories import Category, read_category
from app.domains.connectors.providers.discourse.client import (
    CLOSED,
    DiscourseClient,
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
# Topics that a delta reads again although no list shows a change: a minute or two of the
# limit, and every topic of a forum of 2,400 once a day when it syncs hourly.
REVIEWS = 100
WALK, CONFIRM, DONE = "walk", "confirm", "done"

Cursor = dict[str, Any]


@dataclass(frozen=True)
class Found:
    row: dict[str, Any]
    category: Category
    text: str | None
    text_hash: str


def start(settings: Settings, known: dict[str, str], reviewed: str = "") -> Cursor:
    return {
        "phase": WALK,
        "site": settings.account.site,
        "chosen": list(settings.categories),
        "index": 0,
        "page": 0,
        "offset": 0,
        "read": 0,
        "known": known,
        "seen": {},
        "refused": [],
        "reviewed": reviewed,
    }


def _acl(category: Category) -> str:
    return category.access.digest()[:16]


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
    client: DiscourseClient, category: int, page: int, only: Collection[int] = ()
) -> tuple[list[dict[str, Any]], bool]:
    """One page of a category, oldest first. ``only``: ask for these topics."""
    params: list[tuple[str, str | int]] = [
        ("category", category),
        ("no_subcategories", "true"),
        ("order", "created"),
        ("ascending", "true"),
        ("page", page),
        ("per_page", PER_PAGE),
    ]
    if only:
        params.append(("topic_ids", ",".join(str(number) for number in only)))
    data = await client.get("/latest.json", params)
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
    except CLOSED:
        return None, None
    except ConnectorContentError:
        if prior is None:
            return None, None
        # Unreadable for now: the stored text stays, with today's readers, and is read again.
        kept = f"|{prior[1]}|{_acl(category)}|{category.number}"
        return Found(row, category, None, prior[1]), kept
    if not posts and not topic.truncated:
        return None, None
    text = topic_text(topic.row, row["id"], category.name, posts, truncated=topic.truncated)
    digest = hash_text(text)
    kept = f"{_mark(row, category)}|{digest}|{_acl(category)}|{category.number}"
    return Found(row, category, text, digest), kept


async def _open_category(
    client: DiscourseClient, settings: Settings, state: Cursor, number: int
) -> Category | None:
    try:
        category = await read_category(client, settings.account, number)
    except ConnectorContentError:
        return None  # not clear: its topics are asked for by id
    if category is None:
        state["refused"].append(number)
    return category


async def _open_list(
    client: DiscourseClient, state: Cursor, number: int, page: int
) -> tuple[list[dict[str, Any]], bool] | None:
    try:
        return await _list(client, number, page)
    except CLOSED:
        state["refused"].append(number)
    except ConnectorContentError:
        pass
    return None


async def walk(
    client: DiscourseClient, settings: Settings, state: Cursor, page_size: int
) -> tuple[list[Found], Cursor]:
    """Lists until something was found, the share of this call is used, or all is listed."""
    state = {**state, "seen": dict(state["seen"]), "refused": list(state["refused"])}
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
            categories[number] = await _open_category(client, settings, state, number)
        category = categories[number]
        lists += 1
        page, offset = state["page"], state["offset"]
        listed = None if category is None else await _open_list(client, state, number, page)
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
                acl = _acl(category)
                seen[key] = f"{prior[0]}|{prior[1]}|{acl}|{number}"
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


def to_review(known: dict[str, str], seen: dict[str, str], after: str) -> list[str]:
    """The next share of the topics that this run listed but did not read."""
    quiet = sorted(key for key, kept in seen.items() if kept == known.get(key))
    behind = [key for key in quiet if key > after]
    return (behind + quiet[: len(quiet) - len(behind)])[:REVIEWS]


def _number(settings: Settings, key: str) -> int | None:
    site, _, number = key.partition(":")
    return int(number) if site == settings.account.site and number.isdecimal() else None


async def recheck(
    client: DiscourseClient,
    settings: Settings,
    key: str,
    kept: str,
    categories: dict[int, Category | None],
) -> tuple[Found | None, str | None]:
    """A known topic read by its id: what changed (its text or its readers), and what to keep.
    Nothing to keep means that it is gone or refused. An unclear answer changes nothing."""
    look, text_hash, acl, _ = kept.split("|")
    number = _number(settings, key)
    try:
        topic = await open_topic(client, number) if number is not None else None
        if topic is None or topic.category not in settings.categories:
            return None, None
        if topic.category not in categories:
            categories[topic.category] = await read_category(
                client, settings.account, topic.category
            )
        category = categories[topic.category]
        if category is None:
            return None, None
        posts = await read_posts(client, topic)
    except CLOSED:
        return None, None
    except ConnectorContentError:
        return None, kept
    if not posts and not topic.truncated:
        return None, None
    row = topic.row
    text = topic_text(row, row["id"], category.name, posts, truncated=topic.truncated)
    digest = hash_text(text)
    found = Found(row, category, text, digest)
    changed = (digest, _acl(category)) != (text_hash, acl)
    return found if changed else None, f"{look}|{digest}|{_acl(category)}|{category.number}"


async def find_gone(client: DiscourseClient, settings: Settings, keys: list[str]) -> set[str]:
    """Which topics may be removed after a full pass that did not list them.

    One that is still there stays only when a list shows it now: then the next delta reports it
    with the readers of today. Lists leave out what the API user has muted; such a topic would
    keep its old readers for ever.
    """
    gone: set[str] = set()
    there: dict[int, dict[int, str]] = {}
    for key in keys:
        if client.requests >= MAX_REQUESTS:
            break  # the others are asked for after the next full pass
        number = _number(settings, key)
        try:
            topic = await open_topic(client, number) if number is not None else None
            if topic is None or topic.category not in settings.categories:
                gone.add(key)
            elif (
                topic.truncated
                or any(is_shown(post) for post in topic.first)
                or await read_posts(client, topic)
            ):
                there.setdefault(topic.category, {})[topic.row["id"]] = key
            else:
                gone.add(key)
        except CLOSED:
            gone.add(key)
        except ConnectorContentError:
            continue  # not clear, so not known to be gone
    for category, topics in there.items():
        rows: list[dict[str, Any]] = []
        try:
            if await read_category(client, settings.account, category) is not None:
                rows, _ = await _list(client, category, 0, topics)
        except CLOSED:
            pass
        except ConnectorContentError:
            continue
        listed = {row["id"] for row in rows if _listed(row, category)}
        gone |= {key for number, key in topics.items() if number not in listed}
    return gone
