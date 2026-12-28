"""Reads the linked entries and assets of a page, level by level and with a fixed number.

The bounds are per document, so a listing and a later download write the same text.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from app.domains.connectors.providers.contentful.client import (
    ContentfulClient,
    ContentfulRefusedError,
)
from app.domains.connectors.providers.contentful.config import ID_PATTERN, Settings
from app.domains.connectors.providers.contentful.render import (
    ALL_LOCALES,
    Linked,
    Source,
    links_of,
    type_of,
)
from app.domains.connectors.providers.contentful.schema import dicts, ident

MAX_PER_DOCUMENT = 50
_CHUNK = 50


def read_query(locale: str, *, asset: bool = False) -> dict[str, str]:
    """The language, and for entries no linked ones: Contentful sends one level of them by itself,
    which makes answers large. An asset has one file per language; with all languages the default
    one is taken."""
    wanted = "" if asset and locale == ALL_LOCALES else locale
    return {**({} if asset else {"include": "0"}), **({"locale": wanted} if wanted else {})}


async def by_ids(
    client: ContentfulClient, path: str, ids: Sequence[str], more: dict[str, str]
) -> dict[str, dict[str, Any]]:
    """What Contentful still publishes of ``ids``; a part it refuses is left out."""
    if not ids:
        return {}
    query = {"sys.id[in]": ",".join(ids), "limit": str(len(ids)), **more}
    try:
        answer = await client.get(path, query)
    except ContentfulRefusedError:
        if len(ids) == 1:
            return {}
        half = len(ids) // 2
        first = await by_ids(client, path, ids[:half], more)
        return {**first, **await by_ids(client, path, ids[half:], more)}
    return {ident(row): row for row in dicts(answer.get("items"), path) if ident(row)}


async def read_linked(
    client: ContentfulClient,
    roots: Sequence[dict[str, Any]],
    source: Source,
    settings: Settings,
) -> list[Linked]:
    """For every root, what may be written into it. The links of an entry whose content type
    was not chosen are not followed."""
    depth, chosen = settings.link_depth, settings.linked_types
    wanted: list[dict[str, list[str]]] = [{"Entry": [], "Asset": []} for _ in roots]
    frontier = [[root] for root in roots]
    entries: dict[str, dict[str, Any]] = {}
    assets: dict[str, dict[str, Any]] = {}
    asked: set[str] = set()
    # One level more than is written out, for the titles of the last links.
    for _level in range(depth + 1 if depth else 0):
        found: list[list[str]] = []
        missing: dict[str, None] = {}
        for index, root in enumerate(roots):
            new: list[str] = []
            for entry in frontier[index]:
                for kind, key in links_of(entry, source):
                    known = wanted[index][kind]
                    skip = key in known or len(known) >= MAX_PER_DOCUMENT
                    if skip or (kind == "Entry" and key == ident(root)):
                        continue
                    if not re.fullmatch(ID_PATTERN, key):
                        continue
                    known.append(key)
                    if kind == "Entry":
                        new.append(key)
                        if key not in asked:
                            missing[key] = None
            found.append(new)
        ids = list(missing)
        asked.update(ids)
        for start in range(0, len(ids), _CHUNK):
            chunk = ids[start : start + _CHUNK]
            query = read_query(source.locale)
            entries.update(await by_ids(client, "entries", chunk, query))
        frontier = [
            [entries[key] for key in new if key in entries and type_of(entries[key]) in chosen]
            for new in found
        ]
    files = list(dict.fromkeys(key for row in wanted for key in row["Asset"]))
    for start in range(0, len(files), _CHUNK):
        query = read_query(source.locale, asset=True)
        assets.update(await by_ids(client, "assets", files[start : start + _CHUNK], query))
    return [
        Linked(
            entries={key: entries[key] for key in row["Entry"] if key in entries},
            assets={key: assets[key] for key in row["Asset"] if key in assets},
            depth=depth,
            chosen=chosen,
            file_names=settings.include_assets,
        )
        for row in wanted
    ]
