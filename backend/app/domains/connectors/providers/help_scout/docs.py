"""Who can read a Docs article, and single records of the Docs API."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.help_scout.access import Mode, is_open_site
from app.domains.connectors.providers.help_scout.client import HelpScoutClient, record
from app.domains.connectors.providers.help_scout.directory import account_ids
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import ConnectorContentError

_ID = re.compile(r"[A-Za-z0-9]{1,40}", re.ASCII)


def is_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


@dataclass(frozen=True)
class Openness:
    """``mode`` of a collection, and ``closed`` for its parts that are not on the web."""

    mode: Mode
    closed: Mode


async def _site(client: HelpScoutClient, site_id: str) -> dict[str, Any] | None:
    try:
        return record(await client.docs(f"/v1/sites/{site_id}"), "site")
    except ConnectorContentError:
        return None


async def _is_open(client: HelpScoutClient, site_id: str, site: Mapping[str, Any]) -> bool:
    try:
        data = await client.docs(f"/v1/sites/{site_id}/restricted")
    except ConnectorContentError:
        return False  # not known whether visitors must sign in
    return is_open_site(site, record(data, "restriction"))


def _made_by(row: Mapping[str, Any], ids: frozenset[str]) -> bool:
    return any(f"u{row.get(name)}" in ids for name in ("createdBy", "updatedBy"))


async def openness(
    client: HelpScoutClient,
    collection: Mapping[str, Any],
    memory: ScopedMemory[frozenset[str]],
) -> Openness:
    """The users of the app's account are named as readers only when something shows that
    the Docs key reads the same account: who made the collection or site, or the inbox of
    the site. Two keys of two accounts must not open one's articles to the other's users."""
    visibility = collection.get("visibility")
    if visibility not in ("public", "private"):
        return Openness("unknown", "unknown")
    ids = await account_ids(client, memory)
    site_id = str(collection.get("siteId"))
    proven = _made_by(collection, ids)
    site = None
    if is_id(site_id) and (visibility == "public" or not proven):
        site = await _site(client, site_id)
    if site is not None:
        proven = proven or _made_by(site, ids) or f"m{site.get('mailboxId')}" in ids
    closed: Mode = "users" if proven else "unknown"
    if visibility == "public" and site is not None and await _is_open(client, site_id, site):
        return Openness("public", closed)
    return Openness(closed, closed)


async def is_public_category(client: HelpScoutClient, category_id: str) -> bool:
    data = await client.docs(f"/v1/categories/{category_id}")
    return record(data, "category").get("visibility") == "public"


async def read_article(client: HelpScoutClient, article_id: str) -> dict[str, Any] | None:
    """The published version; None when the article is not published."""
    article = record(await client.docs(f"/v1/articles/{article_id}"), "article")
    status = article.get("status")
    if status == "notpublished":
        return None
    if status != "published":
        raise ConnectorContentError("Help Scout did not say if an article is published.")
    return article


async def article_mode(
    client: HelpScoutClient,
    article: Mapping[str, Any],
    memory: ScopedMemory[frozenset[str]],
) -> Mode:
    """Who can read the article now."""
    collection_id = article.get("collectionId")
    if not is_id(collection_id):
        raise ConnectorContentError("Help Scout did not say where an article is.")
    data = await client.docs(f"/v1/collections/{collection_id}")
    found = await openness(client, record(data, "collection"), memory)
    if found.mode != "public":
        return found.mode
    categories = article.get("categories")
    if not isinstance(categories, list):
        return found.closed
    for category_id in categories:
        try:
            if not (is_id(category_id) and await is_public_category(client, category_id)):
                return found.closed
        except ConnectorContentError:
            return found.closed
    return found.mode
