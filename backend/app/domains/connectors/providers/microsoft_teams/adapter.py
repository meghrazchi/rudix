"""Microsoft Teams adapter: threads of chosen standard channels, readable by team members."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx

from app.core.logging import get_logger
from app.domains.connectors.providers.microsoft_teams import delta_pass, discovery, full_pass
from app.domains.connectors.providers.microsoft_teams.access import team_members
from app.domains.connectors.providers.microsoft_teams.client import (
    GRAPH_BASE,
    GraphClient,
    GraphNotFoundError,
    GraphSession,
)
from app.domains.connectors.providers.microsoft_teams.config import (
    TEAM_ID,
    chosen_channels,
    parse_item_id,
)
from app.domains.connectors.providers.microsoft_teams.normalizer import (
    ItemContext,
    Thread,
    build_item,
    render_thread,
)
from app.domains.connectors.providers.microsoft_teams.text_cache import ThreadTextCache
from app.domains.connectors.providers.microsoft_teams.threads import thread_document
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

_logger = get_logger("connectors.microsoft_teams")
_DOWNLOAD_ATTEMPTS = 3
_MAX_DOWNLOAD_WAIT_SECONDS = 10


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _context(
    organization_id: str, connection_id: str, external_source_id: str | None
) -> ItemContext:
    return ItemContext(
        organization_id=UUID(organization_id),
        connection_id=UUID(connection_id),
        external_source_id=UUID(external_source_id) if external_source_id else None,
    )


class MicrosoftTeamsAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = GraphClient(transport)
        self._now = now
        self._sleep = sleep
        self._texts = ThreadTextCache()

    def _items(
        self,
        threads: Iterable[Thread],
        *,
        credential: dict[str, Any],
        context: ItemContext,
        channel_name: str,
    ) -> tuple[list[NormalizedExternalItem], list[str]]:
        """Items of the threads, and the ids of threads with nothing readable left."""
        items: list[NormalizedExternalItem] = []
        empty: list[str] = []
        for thread in threads:
            rendered = render_thread(thread)
            if rendered is None:
                empty.append(thread.item_id)
                continue
            self._texts.put(str(credential["access_token"]).strip(), thread.item_id, rendered)
            items.append(build_item(thread, rendered, context=context, channel_name=channel_name))
        return items, empty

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
        async with self._client.session(decrypted_credential) as graph:
            step = await full_pass.full_step(
                graph,
                cursor,
                channels=chosen_channels(decrypted_credential, provider_source_id),
                credential=decrypted_credential,
                page_size=page_size,
                now=self._now,
            )
        items, _ = self._items(
            step.threads,
            credential=decrypted_credential,
            context=_context(organization_id, connection_id, external_source_id),
            channel_name=step.channel_name,
        )
        return ItemPage(
            items=items, next_cursor=step.next_cursor, has_more=step.next_cursor is not None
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
        async with self._client.session(decrypted_credential) as graph:
            step = await delta_pass.delta_step(
                graph,
                cursor,
                channels=chosen_channels(decrypted_credential, provider_source_id),
                credential=decrypted_credential,
                page_size=page_size,
                now=self._now,
            )
        items, empty = self._items(
            step.threads,
            credential=decrypted_credential,
            context=_context(organization_id, connection_id, external_source_id),
            channel_name=step.channel_name,
        )
        changes = [DeltaItem(provider_item_id=item.provider_item_id, item=item) for item in items]
        changes += [
            DeltaItem(provider_item_id=item_id, is_deleted=True)
            for item_id in (*empty, *step.deleted_ids)
        ]
        return DeltaPage(items=changes, next_cursor=step.next_cursor, has_more=step.has_more)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        parsed = parse_item_id(provider_item_id)
        if parsed is None:
            return None
        channel, thread_id = parsed
        token = str(decrypted_credential.get("access_token") or "").strip()
        rendered = self._texts.pop(token, provider_item_id)
        if rendered is None:
            async with self._client.session(decrypted_credential) as graph:
                rendered = await self._patiently(lambda: thread_document(graph, channel, thread_id))
        if rendered is None:
            return None
        return rendered[1].encode("utf-8"), f"{thread_id}.txt", "text/plain"

    async def _patiently[T](self, call: Callable[[], Awaitable[T]]) -> T:
        """Short waits only: the sync engine holds a transaction during a download."""
        for _ in range(_DOWNLOAD_ATTEMPTS - 1):
            try:
                return await call()
            except ConnectorRateLimitError as exc:
                await self._sleep(min(exc.retry_after_seconds, _MAX_DOWNLOAD_WAIT_SECONDS))
        return await call()

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """Members of the teams. A team that cannot be read is left out, never guessed."""
        groups: list[GroupMembers] = []
        failed = 0
        async with self._client.session(decrypted_credential) as graph:
            organization = await self._organization(graph)
            if organization is None:
                return []
            for team_id in group_ids:
                if not TEAM_ID.fullmatch(team_id):
                    continue
                url = f"{GRAPH_BASE}/teams/{team_id}/members?$top=999"
                try:
                    members = await graph.all_rows(url, within=(team_id,))
                except GraphNotFoundError:
                    members = []
                except _READ_ERRORS:
                    failed += 1
                    continue
                groups.append(team_members(team_id, members, organization=organization))
        if failed:
            _logger.warning("connector.teams.members_unreadable", teams=failed)
        return groups

    async def _organization(self, graph: GraphSession) -> dict[str, Any] | None:
        """The tenant's id and proven domains; without them no address can be trusted."""
        url = f"{GRAPH_BASE}/organization?$select=id,verifiedDomains"
        try:
            found = await graph.all_rows(url, within=("organization",))
        except _READ_ERRORS:
            found = []
        if len(found) != 1:
            _logger.warning("connector.teams.organization_unreadable")
            return None
        return found[0]

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with self._client.session(decrypted_credential) as graph:
            return await discovery.discover(graph, query=query, cursor=cursor, page_size=page_size)


_READ_ERRORS = (
    ConnectorPermissionError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
