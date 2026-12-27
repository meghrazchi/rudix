"""The text of one page or row, with who may read it at that moment."""

from __future__ import annotations

import re
from typing import Any

from app.domains.connectors.providers.coda.client import CodaClient, CodaMissingError
from app.domains.connectors.providers.coda.config import DOC_PATTERN, ID_PATTERN
from app.domains.connectors.providers.coda.normalizer import (
    is_enough_text,
    one_line,
    page_text,
    row_text,
)
from app.domains.connectors.providers.coda.reader import read_access, read_table_columns
from app.domains.connectors.providers.coda.walker import Memory
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    Download,
)

LINES_PER_CALL = 500
_PAGE = re.compile(f"page:({DOC_PATTERN}):({ID_PATTERN})")
_ROW = re.compile(f"row:({DOC_PATTERN}):({ID_PATTERN}):({ID_PATTERN})")


async def read_content(
    client: CodaClient,
    memory: Memory,
    credential: dict[str, Any],
    provider_item_id: str,
    metadata: dict[str, Any],
) -> Download | None:
    page = _PAGE.fullmatch(provider_item_id)
    row = _ROW.fullmatch(provider_item_id)
    found = page or row
    if found is None:
        return None
    doc_id = found[1]
    try:
        doc = await client.get(f"docs/{doc_id}")
        name = one_line(doc.get("name")) or doc_id
        if page is not None:
            title, text = await _page(client, name, doc_id, page[2])
        else:
            known = memory.rows.pop(
                credential, (provider_item_id, str(metadata.get("version") or ""))
            )
            title, text = known or await _row(client, name, *found.groups())
        access = await read_access(client, doc_id, doc)
    except (CodaMissingError, ConnectorPermissionError) as exc:
        raise ConnectorContentError("The Coda item cannot be read any more.") from exc
    return _download(title, text, access)


def _download(title: str, text: str, access: ItemAccess) -> Download:
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
    return Download(text.encode("utf-8"), f"{name}.txt", "text/plain", access)


async def _page(client: CodaClient, doc_name: str, doc_id: str, page_id: str) -> tuple[str, str]:
    path = f"docs/{doc_id}/pages/{page_id}"
    page = await client.get(path)
    if page.get("contentType") != "canvas":
        raise ConnectorContentError("The Coda page has no text of its own.")
    query = {"limit": str(LINES_PER_CALL), "contentFormat": "plainText"}
    lines = await client.every(f"{path}/content", query, enough=is_enough_text)
    return page_text(doc_name, page, lines)


async def _row(
    client: CodaClient, doc_name: str, doc_id: str, table_id: str, row_id: str
) -> tuple[str, str]:
    path = f"docs/{doc_id}/tables/{table_id}"
    table = await client.get(path)
    columns = await read_table_columns(client, doc_id, table_id)
    row = await client.get(f"{path}/rows/{row_id}", {"valueFormat": "simpleWithArrays"})
    found = row_text(doc_name, one_line(table.get("name")), columns, row)
    if found is None:
        raise ConnectorContentError("The Coda row is empty now.")
    return found
