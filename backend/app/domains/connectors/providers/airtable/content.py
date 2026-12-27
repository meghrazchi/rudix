"""The text of one record, or the bytes of one file."""

from __future__ import annotations

import re
from typing import Any

from app.domains.connectors.providers.airtable.client import AirtableClient
from app.domains.connectors.providers.airtable.config import (
    BASE_PATTERN,
    FILE_PATTERN,
    RECORD_PATTERN,
    TABLE_PATTERN,
    Settings,
)
from app.domains.connectors.providers.airtable.normalizer import (
    Content,
    attachments,
    comment_entries,
    record_content,
    values_of,
)
from app.domains.connectors.providers.airtable.schema import dicts, one_line
from app.domains.connectors.providers.airtable.walker import AS_TEXT, Memory, load_base
from app.domains.connectors.sdk.transcript import Entry
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

COMMENTS_PER_PAGE = 100
# Of a record with more comments the newest ones are read.
MAX_COMMENT_PAGES = 10
_RECORD = re.compile(f"record:({BASE_PATTERN}):({TABLE_PATTERN}):({RECORD_PATTERN})")
_FILE = re.compile(f"file:({BASE_PATTERN}):({TABLE_PATTERN}):({RECORD_PATTERN}):({FILE_PATTERN})")


async def read_content(
    client: AirtableClient,
    settings: Settings,
    memory: Memory,
    credential: dict[str, Any],
    provider_item_id: str,
) -> tuple[bytes, str, str] | None:
    if (known := memory.contents.pop(credential, provider_item_id)) is not None:
        return _document(known, [])
    record = _RECORD.fullmatch(provider_item_id)
    found = record or _FILE.fullmatch(provider_item_id)
    if found is None:
        return None
    if found[1] not in settings.base_ids:
        raise ConnectorContentError("The Airtable base is no longer chosen.")
    try:
        if record is not None:
            return await _read_record(client, settings, memory, credential, *record.groups())
        return await _read_file(client, settings, *found.groups())
    except ConnectorPermissionError as exc:
        # Airtable answers the same for a deleted record as for one it does not show.
        raise ConnectorContentError("The Airtable record cannot be read any more.") from exc


def _document(content: Content, comments: list[Entry]) -> tuple[bytes, str, str]:
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in content.title)[:100]
    return content.text(comments).encode("utf-8"), f"{name}.txt", "text/plain"


async def _read_record(
    client: AirtableClient,
    settings: Settings,
    memory: Memory,
    credential: dict[str, Any],
    base_id: str,
    table_id: str,
    record_id: str,
) -> tuple[bytes, str, str]:
    base = await load_base(client, credential, memory, base_id)
    table = base.table(table_id)
    if table is None:
        raise ConnectorContentError("The Airtable table no longer exists.")
    path = f"{base_id}/{table_id}/{record_id}"
    query = {**AS_TEXT, "returnFieldsByFieldId": "true"}
    content = record_content(base, table, await client.get(path, query, base_id=base_id))
    if content is None:
        raise ConnectorContentError("The Airtable record is empty now.")
    comments: list[Entry] = []
    if settings.include_comments:
        comments = comment_entries(await _comments(client, base_id, path))
    return _document(content, comments)


async def _comments(client: AirtableClient, base_id: str, path: str) -> list[dict[str, Any]]:
    """Newest first, as Airtable lists them."""
    found: list[dict[str, Any]] = []
    offset = None
    for _ in range(MAX_COMMENT_PAGES):
        query = {"pageSize": str(COMMENTS_PER_PAGE), **({"offset": offset} if offset else {})}
        answer = await client.get(f"{path}/comments", query, base_id=base_id)
        found += dicts(answer.get("comments"), "comments")
        offset = answer.get("offset")
        if not offset:
            break
    return found


async def _read_file(
    client: AirtableClient,
    settings: Settings,
    base_id: str,
    table_id: str,
    record_id: str,
    file_id: str,
) -> tuple[bytes, str, str] | None:
    # The address works for two hours, so it is asked for right before it is used.
    record = await client.get(
        f"{base_id}/{table_id}/{record_id}", {"returnFieldsByFieldId": "true"}, base_id=base_id
    )
    entry = attachments(values_of(record).values()).get(file_id)
    if entry is None:
        raise ConnectorContentError("The Airtable file no longer exists.")
    name = one_line(entry.get("filename"))
    mime = settings.mime_for(name)
    if mime is None:
        return None
    content = await client.download(str(entry.get("url") or ""), settings.max_bytes)
    return None if content is None else (content, name, mime)
