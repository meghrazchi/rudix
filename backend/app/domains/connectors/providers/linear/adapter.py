"""The Linear adapter: the connector contract on top of the walker."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime
from uuid import UUID

import httpx

from app.domains.connectors.providers.linear.client import linear_client
from app.domains.connectors.providers.linear.config import parse_settings
from app.domains.connectors.providers.linear.content import KINDS, load_by_id
from app.domains.connectors.providers.linear.directory import LIST_PAGE, team_groups
from app.domains.connectors.providers.linear.normalizer import Document, Scope
from app.domains.connectors.providers.linear.queries import Query
from app.domains.connectors.providers.linear.registration import TEAM_ID_PATTERN
from app.domains.connectors.providers.linear.walker import DONE, FullPassNeededError, Walker
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    SourcePage,
)

# Longer texts are read again when they are needed instead of being kept.
MAX_KEPT_CHARS = 100_000


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )


class LinearConnectorAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now
        # A listing already holds the text; without this every item would cost a second request.
        self._texts: ScopedMemory[str] = ScopedMemory(max_entries=400)

    def _keep(self, credential: dict, documents: Iterable[Document]) -> None:
        for document in documents:
            if len(document.text) <= MAX_KEPT_CHARS:
                self._texts.put(credential, document.item.provider_item_id, document.text)
            else:  # an older text must not be taken for this one
                self._texts.pop(credential, document.item.provider_item_id)

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        """Full pass. It ends with an empty page, because the engine keeps the cursor of the
        last request: that one then says where the first delta starts."""
        if cursor.get("kind") == DONE:
            return ItemPage(items=[])
        settings = parse_settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with linear_client(decrypted_credential, self._transport) as client:
            walker = Walker(client, settings, scope, page_size=page_size, now=self._now())
            documents, following = await walker.full_page(cursor)
        self._keep(decrypted_credential, documents)
        return ItemPage(
            items=[document.item for document in documents], next_cursor=following, has_more=True
        )

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        settings = parse_settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with linear_client(decrypted_credential, self._transport) as client:
            walker = Walker(client, settings, scope, page_size=page_size, now=self._now())
            try:
                page = await walker.changes(cursor)
            except FullPassNeededError:
                return DeltaPage(full_pass_needed=True)
        self._keep(decrypted_credential, page.documents)
        items = [DeltaItem(d.item.provider_item_id, item=d.item) for d in page.documents]
        items += [DeltaItem(item_id, is_deleted=True) for item_id in page.gone]
        return DeltaPage(items=items, next_cursor=page.cursor, has_more=page.cursor["kind"] != DONE)

    async def download_file_content(
        self, *, provider_item_id: str, mime_type: str | None, decrypted_credential: dict
    ) -> tuple[bytes, str, str] | None:
        name, _, item_id = provider_item_id.partition(":")
        kind = KINDS.get(name)
        if kind is None or re.fullmatch(TEAM_ID_PATTERN, item_id) is None:
            return None
        text = self._texts.pop(decrypted_credential, provider_item_id)
        if text is None:
            settings = parse_settings(decrypted_credential)
            # Only the text is used, so it does not matter whose item this is.
            nobody = Scope(UUID(int=0), UUID(int=0))
            async with linear_client(decrypted_credential, self._transport) as client:
                found = await load_by_id(client, nobody, settings, kind, [item_id])
            if not found:
                raise ConnectorContentError("Linear item no longer exists")
            access = found[0].item.access or ItemAccess.unknown()
            return Download(found[0].text.encode("utf-8"), f"{name}.txt", "text/plain", access)
        return text.encode("utf-8"), f"{name}.txt", "text/plain"

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        async with linear_client(decrypted_credential, self._transport) as client:
            return await team_groups(client, group_ids)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Teams whose issues the signed-in person can read."""
        name = (query or "").strip()
        variables = {
            "filter": {"name": {"containsIgnoreCase": name}} if name else None,
            "first": max(1, min(page_size, LIST_PAGE)),
            "after": cursor,
        }
        async with linear_client(decrypted_credential, self._transport) as client:
            teams, following = await client.page(Query.TEAMS, "teams", variables)
        return SourcePage(
            sources=[
                ExternalSource(
                    provider_source_id=team["id"],
                    name=str(team.get("name") or "").strip() or str(team.get("key") or "Team"),
                    source_type="team",
                    metadata={"private": team.get("visibility") != "public"},
                )
                for team in teams
            ],
            next_cursor=following,
        )
