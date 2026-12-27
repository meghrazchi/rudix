"""The text of one file and of its comments, as stored in Rudix.

``GET file`` counts against Figma's smallest limit, so a file is read with one call. Only when
it is too large for one answer its pages are read one by one; the text of pages already read
stays in memory for a while, so a limit in the middle does not start the file over.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.providers.figma.client import (
    FigmaClient,
    FigmaTooLargeError,
    decode,
    rows,
)
from app.domains.connectors.providers.figma.layers import children_of, page_text
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

# The decoded JSON takes several times as much memory.
MAX_FILE_BYTES = 24 * 1024 * 1024
MAX_PAGES = 100
MAX_PAGE_TEXT = 300_000
MAX_FILE_TEXT = 2_000_000
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_KINDS = {"figma": "Figma design", "figjam": "FigJam board"}

PageMemory = ScopedMemory[str]


def clean(text: object) -> str:
    """``text`` without signs that cannot be stored: half characters and zero bytes."""
    return str(text or "").encode("utf-8", "replace").decode().replace("\x00", "").strip()


def parse_time(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _pages(data: dict[str, Any]) -> list[dict[str, Any]]:
    document = data.get("document")
    if not isinstance(document, dict):
        raise ConnectorProviderUnavailableError("The answer of Figma has no document.")
    return children_of(document)


async def _in_thread[T](read: Callable[[dict[str, Any]], T], content: bytes) -> T:
    """Large answers are decoded beside the event loop, which has other work to do."""
    return await asyncio.to_thread(lambda: read(decode(content)))


def _render(data: dict[str, Any], texts: list[str]) -> str:
    body = "\n\n".join(texts)
    if len(body) > MAX_FILE_TEXT:
        body = f"{body[:MAX_FILE_TEXT]}\n\n(This file holds more text than can be read.)"
    kind = _KINDS.get(str(data.get("editorType") or ""))
    return render_document(
        clean(data.get("name")) or "Figma file", fields={"Type": kind}, body=clean(body)
    )


def _whole(data: dict[str, Any]) -> str:
    return _render(data, [page_text(page, limit=MAX_PAGE_TEXT) for page in _pages(data)])


async def file_text(
    client: FigmaClient, key: str, *, memory: PageMemory, credential: dict[str, Any]
) -> str:
    try:
        content = await client.read(f"/v1/files/{key}", max_bytes=MAX_FILE_BYTES)
    except FigmaTooLargeError:
        return await _page_by_page(client, key, memory, credential)
    return await _in_thread(_whole, content)


async def _page_by_page(
    client: FigmaClient, key: str, memory: PageMemory, credential: dict[str, Any]
) -> str:
    outline = await client.get(f"/v1/files/{key}", {"depth": 1})
    version = str(outline.get("version") or "")
    pages = _pages(outline)
    texts = []
    for page in pages[:MAX_PAGES]:
        page_id = str(page.get("id") or "")
        text = memory.get(credential, (key, version, page_id)) if version else None
        if text is None:
            text = await _one_page(client, key, page_id, page)
            if version:
                memory.put(credential, (key, version, page_id), text)
        texts.append(text)
    if len(pages) > MAX_PAGES:
        texts.append("(This file has more pages than can be read.)")
    return _render(outline, texts)


async def _one_page(client: FigmaClient, key: str, page_id: str, page: dict[str, Any]) -> str:
    def read(data: dict[str, Any]) -> str:
        nodes = data.get("nodes")
        node = nodes.get(page_id) if isinstance(nodes, dict) else None
        # Null: the page was removed after the list of pages was read.
        found = node.get("document") if isinstance(node, dict) else None
        return page_text(found if isinstance(found, dict) else page, limit=MAX_PAGE_TEXT)

    try:
        content = await client.read(
            f"/v1/files/{key}/nodes", {"ids": page_id}, max_bytes=MAX_FILE_BYTES
        )
    except FigmaTooLargeError:
        return f"{page_text(page, limit=MAX_PAGE_TEXT)}\n(This page is too large to be read.)"
    return await _in_thread(read, content)


# -- comments ---------------------------------------------------------------------------


async def read_comments(client: FigmaClient, key: str) -> list[dict[str, Any]]:
    data = await client.get(f"/v1/files/{key}/comments")
    return [entry for entry in rows(data, "comments") if str(entry.get("message") or "").strip()]


def latest(comments: list[dict[str, Any]]) -> datetime:
    return max((parse_time(entry.get("created_at")) or EPOCH for entry in comments), default=EPOCH)


def comments_title(file_name: str) -> str:
    return f"Comments on {file_name}"


def comments_text(file_name: str, comments: list[dict[str, Any]]) -> str:
    """All comments by time; each says which thread it belongs to."""
    numbers = {
        str(entry.get("id")): str(entry["order_id"]) for entry in comments if entry.get("order_id")
    }

    def author(entry: dict[str, Any]) -> str:
        user = entry.get("user")
        name = clean((user if isinstance(user, dict) else {}).get("handle"))
        parent = str(entry.get("parent_id") or "")
        number = numbers.get(parent or str(entry.get("id")))
        role = ("reply to comment" if parent else "comment") + (f" {number}" if number else "")
        return f"{name or 'Someone'}, {role}"

    # Two comments of the same second keep one order, whatever order Figma sends.
    ordered = sorted(comments, key=lambda entry: str(entry.get("id")))
    return render_document(
        comments_title(file_name),
        entries=[
            Entry(
                author(entry),
                clean(entry["message"]),
                parse_time(entry.get("created_at")) or EPOCH,
            )
            for entry in ordered
        ],
    )
