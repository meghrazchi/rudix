"""Reads one entry or asset again for its document."""

from __future__ import annotations

import re

from app.domains.connectors.providers.contentful.client import ContentfulClient
from app.domains.connectors.providers.contentful.config import ID_PATTERN, Settings
from app.domains.connectors.providers.contentful.links import by_ids, locale_query, read_linked
from app.domains.connectors.providers.contentful.normalizer import (
    ASSET_PREFIX,
    ENTRY_PREFIX,
    asset_file,
)
from app.domains.connectors.providers.contentful.render import Source, Writer, type_of
from app.domains.connectors.providers.contentful.schema import Schema
from app.domains.connectors.services.provider_adapter import ConnectorContentError

_GONE = "This Contentful item is not published any more."


async def read_content(
    client: ContentfulClient, settings: Settings, schema: Schema, item_id: str
) -> tuple[bytes, str, str]:
    is_asset = item_id.startswith(ASSET_PREFIX)
    key = item_id.removeprefix(ASSET_PREFIX if is_asset else ENTRY_PREFIX)
    if key == item_id or not re.fullmatch(ID_PATTERN, key):
        raise ConnectorContentError("This is not an item of Contentful.")
    path = "assets" if is_asset else "entries"
    query = locale_query(settings.locale, asset=is_asset)
    found = (await by_ids(client, path, [key], query)).get(key)
    if found is None:
        raise ConnectorContentError(_GONE)
    if is_asset:
        file = asset_file(found, client.account, settings)
        if file is None:
            raise ConnectorContentError("The file of this Contentful asset is not taken.")
        content = await client.download(file.url, settings.max_bytes)
        if content is None:
            raise ConnectorContentError("The Contentful file is larger than the limit.")
        return content, file.name, file.mime_type
    if settings.content_types and type_of(found) not in settings.content_types:
        raise ConnectorContentError(_GONE)
    source = Source(schema, settings.locale)
    (linked,) = await read_linked(client, [found], source, settings.link_depth)
    return Writer(source, linked).document(found).encode(), f"{key}.txt", "text/plain"
