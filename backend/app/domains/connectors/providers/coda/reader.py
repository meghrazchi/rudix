"""Reads that the listing and the download share."""

from __future__ import annotations

import re
from typing import Any

from app.domains.connectors.providers.coda.access import doc_access
from app.domains.connectors.providers.coda.client import CodaClient, CodaRefusedError
from app.domains.connectors.providers.coda.config import ID_PATTERN
from app.domains.connectors.providers.coda.normalizer import Column, read_columns
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)


def checked_id(value: object) -> str:
    """An id that may go into an address. A page without one is not complete."""
    text = str(value or "")
    if re.fullmatch(ID_PATTERN, text) is None:
        raise ConnectorProviderUnavailableError("Coda left out an id.")
    return text


async def read_access(client: CodaClient, doc_id: str, doc: dict[str, Any]) -> ItemAccess:
    """Unknown when the token may not see who the doc is shared with."""
    try:
        permissions = await client.every(f"docs/{doc_id}/acl/permissions", {})
    except (ConnectorPermissionError, CodaRefusedError):
        return ItemAccess.unknown()
    return doc_access(permissions, doc.get("owner"))


async def read_table_columns(client: CodaClient, doc_id: str, table_id: str) -> tuple[Column, ...]:
    return read_columns(await client.every(f"docs/{doc_id}/tables/{table_id}/columns", {}))
