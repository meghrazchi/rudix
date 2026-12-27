"""Content of one item, doc, or file."""

from __future__ import annotations

import re
from typing import Any

from app.domains.connectors.providers.monday.client import MondayClient
from app.domains.connectors.providers.monday.config import ID_PATTERN, Settings
from app.domains.connectors.providers.monday.normalizer import (
    doc_text,
    item_text,
    item_title,
    number,
    rows,
    title_of,
)
from app.domains.connectors.providers.monday.queries import DOC_ID, DOC_TEXT, FILE
from app.domains.connectors.providers.monday.reader import RETIRED, Memory, complete, read_items
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

Content = tuple[bytes, str, str]


async def read_content(
    client: MondayClient,
    settings: Settings,
    memory: Memory,
    credential: dict[str, Any],
    provider_item_id: str,
) -> Content | None:
    kind, _, item_id = provider_item_id.partition(":")
    if re.fullmatch(ID_PATTERN, item_id) is None:
        return None
    if kind == "item":
        title, text = memory.texts.pop(credential, item_id) or await _item(
            client, settings, item_id
        )
    elif kind == "doc":
        title, text = await _doc(client, item_id)
    elif kind == "file":
        return await _file(client, settings, item_id)
    else:
        return None
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
    return text.encode("utf-8"), f"{name}.txt", "text/plain"


async def _item(client: MondayClient, settings: Settings, item_id: str) -> tuple[str, str]:
    item = (await read_items(client, settings, [item_id])).get(item_id)
    if item is None or item.get("state") in RETIRED:
        raise ConnectorContentError("The monday.com item no longer exists.")
    board = item.get("board")
    if not isinstance(board, dict) or str(board.get("id")) not in settings.board_ids:
        # Its new board may have other readers than the ones stored for it.
        raise ConnectorContentError("The monday.com item is on another board now.")
    item = await complete(client, settings, item)
    return item_title(item), item_text(item)


async def _doc(client: MondayClient, object_id: str) -> tuple[str, str]:
    docs = rows(await client.ask(DOC_ID, ids=[object_id]), "docs")
    if not docs:
        raise ConnectorContentError("The monday.com doc no longer exists.")
    data = await client.ask(DOC_TEXT, id=number(docs[0].get("id")))
    export = data.get("export_markdown_from_doc")
    if not isinstance(export, dict):
        raise ConnectorProviderUnavailableError("monday.com sent no text of a doc.")
    markdown = export.get("markdown")
    if export.get("success") is not True or not isinstance(markdown, str):
        raise ConnectorContentError("monday.com cannot export this doc as text.")
    title = title_of(docs[0], f"Doc {object_id}")
    return title, doc_text(title, markdown)


async def _file(client: MondayClient, settings: Settings, asset_id: str) -> Content | None:
    assets = rows(await client.ask(FILE, ids=[asset_id]), "assets")
    if not assets:
        raise ConnectorContentError("The monday.com file no longer exists.")
    name = title_of(assets[0], "")
    mime = settings.mime_for(name)
    if mime is None:
        return None
    # The address works for one hour, so it is asked for right before it is used.
    content = await client.download(str(assets[0].get("public_url") or ""), settings.max_bytes)
    return None if content is None else (content, name, mime)
