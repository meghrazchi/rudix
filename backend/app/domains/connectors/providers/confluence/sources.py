"""What an admin can choose from: the spaces of every approved site, by name."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from app.domains.connectors.providers.confluence.client import ConfluenceClient
from app.domains.connectors.providers.confluence.sites import Site
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import SourcePage

_MAX_CALLS = 8
_LARGEST = 250


async def source_page(
    sites: Sequence[Site],
    client_of: Callable[[Site], ConfluenceClient],
    *,
    query: str | None,
    cursor: str | None,
    page_size: int,
) -> SourcePage:
    """One page of spaces. Confluence has no search for them by a part of the name, so the list
    is looked through here. The spaces of single people are shown only to a search."""
    text = " ".join((query or "").split()).casefold()
    host, _, token = (cursor or "").partition("/")
    position = next((n for n, site in enumerate(sites) if site.host == host), 0)
    size = _LARGEST if text else max(1, min(page_size, _LARGEST))
    found: list[ExternalSource] = []
    following: str | None = None
    for _ in range(_MAX_CALLS):
        site = sites[position]
        spaces, more = await client_of(site).spaces(token or None, size)
        found += [
            _source(space, site, many=len(sites) > 1) for space in spaces if _fits(space, text)
        ]
        if more is None:
            position += 1
        token = more or ""
        following = f"{sites[position].host}/{token}" if position < len(sites) else None
        if found or following is None:
            break
    return SourcePage(found, following)


def _fits(space: dict[str, Any], text: str) -> bool:
    key, name = str(space.get("key") or ""), str(space.get("name") or "")
    if not key or "/" in key:
        return False
    if not text:
        return space.get("type") != "personal"
    return text in name.casefold() or text in key.casefold()


def _source(space: dict[str, Any], site: Site, *, many: bool) -> ExternalSource:
    key = str(space["key"])
    name = str(space.get("name") or "").strip() or key
    label = f"{name} ({key})" + (f" - {site.host}" if many else "")
    return ExternalSource(f"{site.host}/{key}", label, "space", url=f"{site.url}/wiki/spaces/{key}")
