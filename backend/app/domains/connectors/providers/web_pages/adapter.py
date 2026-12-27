"""Web pages adapter: thin; ``walk.py`` goes through the pages, ``site.py`` finds and reads them."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from uuid import UUID

import httpx

from app.domains.connectors.providers.web_pages.addresses import address_of
from app.domains.connectors.providers.web_pages.client import WebClient
from app.domains.connectors.providers.web_pages.config import SiteConfig, parse_config
from app.domains.connectors.providers.web_pages.normalizer import document
from app.domains.connectors.providers.web_pages.robots import RobotsRules
from app.domains.connectors.providers.web_pages.site import (
    Outcome,
    SiteList,
    list_site,
    load_robots,
    read_page,
)
from app.domains.connectors.providers.web_pages.walk import CALL_SECONDS, Memory, Walk, client_for
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    MissingItem,
)


class WebPagesAdapter(ConnectorProviderAdapter):
    # Links of a start page and broken pages: what is missing in a listing is asked for.
    listing_may_omit = True

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._memory = Memory()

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
        walk = self._walk(organization_id, connection_id, provider_source_id, decrypted_credential)
        state = walk.full_state(cursor)
        if state.get("closing"):
            # The run before this one saw every page; its cursor now knows all of them.
            return ItemPage(items=[])
        items, done = await walk.step(state, page_size)
        if done:
            if not state["known"]:
                raise ConnectorPermissionError(
                    "None of the pages of the website could be read. Nothing was removed."
                )
            state["closing"] = True
        return ItemPage(items=items, next_cursor=state, has_more=True)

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
        walk = self._walk(organization_id, connection_id, provider_source_id, decrypted_credential)
        state = walk.delta_state(cursor)
        if state is None:
            return DeltaPage(full_pass_needed=True)
        items, done = await walk.step(state, page_size)
        return DeltaPage(
            items=[DeltaItem(provider_item_id=i.provider_item_id, item=i) for i in items],
            next_cursor=state,
            has_more=not done,
            # What is gone is only removed by a full pass, which asks for each page and holds
            # back when far too much is missing.
            full_pass_needed=done and bool(state["lost"]),
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        config = parse_config(decrypted_credential)
        gone: set[str] = set()
        clock = asyncio.get_running_loop().time
        until = clock() + CALL_SECONDS
        async with self._client(config, decrypted_credential) as client:
            site = self._memory.sites.get(decrypted_credential, "site")
            if site is None or site.config != config.fingerprint():
                listed: SiteList = await list_site(client, config)
            else:
                listed = site.listed
            for item in items:
                address = address_of(item.provider_item_id)
                if (
                    address is None
                    or not config.covers(address)
                    or (listed.complete and address not in listed.pages)
                ):
                    gone.add(item.provider_item_id)
                    continue
                if clock() > until:
                    continue  # not asked, so it stays until the next full pass
                self._memory.texts.pop(decrypted_credential, item.provider_item_id)
                await self._memory.page_pause(decrypted_credential, listed.robots.delay)
                try:
                    result = await read_page(
                        client, config, listed.robots, address, listed=listed.pages
                    )
                except ConnectorProviderUnavailableError:
                    continue
                if result.outcome is Outcome.closed:
                    gone.add(item.provider_item_id)
        return gone

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        config = parse_config(decrypted_credential)
        address = address_of(provider_item_id)
        # The settings may have changed since the page was listed.
        if address is None or not config.covers(address):
            return None
        text = self._memory.texts.pop(decrypted_credential, provider_item_id)
        if text is None:
            text = await self._read_again(config, decrypted_credential, address)
        return text.encode("utf-8", "replace"), "page.txt", "text/plain"

    async def _read_again(self, config: SiteConfig, credential: dict, address: str) -> str:
        async with self._client(config, credential) as client:
            robots: RobotsRules | None = self._memory.robots.get(credential, config.host)
            if robots is None:
                robots = await load_robots(client, config)
                self._memory.robots.put(credential, config.host, robots)
            await self._memory.page_pause(credential, robots.delay)
            # Which pages are listed is known unless the worker was restarted since.
            site = self._memory.sites.get(credential, "site")
            listed = site.listed.pages if site else None
            result = await read_page(client, config, robots, address, listed=listed)
        if result.outcome is not Outcome.read or result.page is None:
            raise ConnectorContentError("The page can no longer be read")
        return document(address, result.page)

    def _client(self, config: SiteConfig, credential: dict) -> WebClient:
        return client_for(self._memory, config, credential, self._transport)

    def _walk(
        self, organization_id: str, connection_id: str, source_id: str | None, credential: dict
    ) -> Walk:
        if source_id:
            # Going on would read the whole website for a part of it.
            raise ConnectorPermissionError("Website connections have no separate sources")
        return Walk(
            self._memory,
            parse_config(credential),
            credential,
            self._transport,
            organization_id=UUID(organization_id),
            connection_id=UUID(connection_id),
        )
