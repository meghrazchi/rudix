"""The bases an administrator can choose from."""

from __future__ import annotations

import re

from app.domains.connectors.providers.airtable.access import can_read
from app.domains.connectors.providers.airtable.client import AirtableClient
from app.domains.connectors.providers.airtable.config import BASE_PATTERN
from app.domains.connectors.providers.airtable.schema import dicts, one_line
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import SourcePage


async def list_sources(
    client: AirtableClient, *, query: str | None, cursor: str | None
) -> SourcePage:
    """One page of Airtable, up to 1,000 bases: the API takes neither a size nor a name."""
    answer = await client.get("meta/bases", {"offset": cursor} if cursor else None)
    wanted = (query or "").strip().casefold()
    sources = []
    for base in dicts(answer.get("bases"), "bases"):
        base_id = str(base.get("id"))
        name = one_line(base.get("name")) or base_id
        known = re.fullmatch(BASE_PATTERN, base_id) is not None and can_read(base)
        if known and wanted in name.casefold():
            sources.append(
                ExternalSource(
                    provider_source_id=base_id,
                    name=name,
                    source_type="base",
                    url=f"https://airtable.com/{base_id}",
                )
            )
    return SourcePage(sources=sources, next_cursor=str(answer.get("offset") or "") or None)
