"""Goes through the pages of a website, in the order of their addresses.

A cursor is ``{"v", "pass", "config", "started", "since", "after", "known", "lost", ...}``.
``known`` maps a digest of every page that was read to its ETag: it tells a new page from a known
one and notices pages that are gone. No address or text is in a cursor.
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.web_pages.addresses import address_of, item_id
from app.domains.connectors.providers.web_pages.client import WebClient
from app.domains.connectors.providers.web_pages.config import SiteConfig
from app.domains.connectors.providers.web_pages.normalizer import document, normalize
from app.domains.connectors.providers.web_pages.robots import RobotsRules
from app.domains.connectors.providers.web_pages.site import (
    Outcome,
    PageResult,
    SiteList,
    list_site,
    read_page,
)
from app.domains.connectors.providers.web_pages.sitemap import moment
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_CURSOR_VERSION = 1
# Pages of one call; the engine allows 300 seconds, a listing may take 120 of them.
CALL_SECONDS = 45.0
# Between any two requests, and what a ``Crawl-delay`` may be before a call reads one page only.
_PAUSE = 0.5
_LONG_PAUSE = 5.0
# Pages in a row that fail before the website itself is asked whether it is there.
_FAILED_IN_A_ROW = 3
# Broken pages of a run that are too many when they are also more than those that answered and
# more than half of the website: one broken folder must not stop every sync at the same place.
_MANY_BROKEN = 10
# A ``lastmod`` can be a date in any time zone, written a while after the change.
_LASTMOD_MARGIN = timedelta(days=2)
_CLOCK_MARGIN = timedelta(hours=1)
_REMEMBERED_TEXT = 200_000


class RememberedSite:
    """A listing with the run and the settings it belongs to."""

    __slots__ = ("config", "listed", "started")

    def __init__(self, started: str, config: str, listed: SiteList) -> None:
        self.started = started
        self.config = config
        self.listed = listed


class Memory:
    """What can be read again, kept apart per connection."""

    def __init__(self) -> None:
        self.sites: ScopedMemory[RememberedSite] = ScopedMemory(max_entries=100)
        self.robots: ScopedMemory[RobotsRules] = ScopedMemory(max_entries=100)
        self.texts: ScopedMemory[str] = ScopedMemory(max_entries=300)
        # Times of the event loop.
        self.requests: ScopedMemory[float] = ScopedMemory(max_entries=1000)

    async def pause(self, credential: dict[str, Any], what: str, seconds: float) -> None:
        """Wait until ``seconds`` have passed since the last ``what`` of this connection."""
        clock = asyncio.get_running_loop().time
        last = self.requests.get(credential, what)
        wait = 0.0 if last is None else min(last + seconds - clock(), seconds)
        if wait > 0:
            await asyncio.sleep(wait)
        self.requests.put(credential, what, clock())

    async def page_pause(self, credential: dict[str, Any], delay: float) -> None:
        """The pause the website asks for between two pages."""
        await self.pause(credential, "page", delay)


def client_for(
    memory: Memory,
    config: SiteConfig,
    credential: dict[str, Any],
    transport: httpx.AsyncBaseTransport | None,
) -> WebClient:
    async def wait() -> None:
        await memory.pause(credential, "request", _PAUSE)

    return WebClient(config.host, wait=wait, transport=transport)


class Walk:
    def __init__(
        self,
        memory: Memory,
        config: SiteConfig,
        credential: dict[str, Any],
        transport: httpx.AsyncBaseTransport | None,
        *,
        organization_id: UUID,
        connection_id: UUID,
    ) -> None:
        self._memory = memory
        self._config = config
        self._credential = credential
        self._transport = transport
        self._organization_id = organization_id
        self._connection_id = connection_id

    # -- cursors -----------------------------------------------------------------------

    def _new(self, kind: str) -> dict[str, Any]:
        return {
            "v": _CURSOR_VERSION,
            "pass": kind,
            "config": self._config.fingerprint(),
            "started": datetime.now(UTC).isoformat(),
            "since": "",
            "after": "",
            "known": {},
            "failed": 0,
            "broken": 0,
            "answered": 0,
            "lost": False,
        }

    def _fits(self, cursor: dict[str, Any]) -> bool:
        """Of this version and these settings."""
        return (
            cursor.get("v") == _CURSOR_VERSION
            and cursor.get("config") == self._config.fingerprint()
        )

    def full_state(self, cursor: dict[str, Any]) -> dict[str, Any]:
        """Where to go on; other settings begin again."""
        if self._fits(cursor) and cursor.get("pass") == "full":
            return {**cursor, "known": dict(cursor["known"])}
        return self._new("full")

    def delta_state(self, cursor: dict[str, Any]) -> dict[str, Any] | None:
        """Where to go on, or a new round after a finished one; None when a full pass is needed."""
        if not self._fits(cursor):
            return None
        known = dict(cursor["known"])
        if cursor["pass"] == "delta":
            return {**cursor, "known": known}
        if cursor["pass"] == "full" and not cursor.get("closing"):
            return None
        return {**self._new("delta"), "since": cursor["started"], "known": known}

    # -- one call ----------------------------------------------------------------------

    async def step(
        self, state: dict[str, Any], page_size: int
    ) -> tuple[list[NormalizedExternalItem], bool]:
        """Read the next pages and move ``state`` on; True when that was the last one.

        After an error that ends a call, what was read before it is returned, so that the next
        call begins with the page that failed and a run always gets on.
        """
        async with client_for(
            self._memory, self._config, self._credential, self._transport
        ) as client:
            site = await self._site(client, state["started"])
            after = address_of(state["after"]) or ""
            left = [address for address in sorted(site.pages) if address > after]
            items: list[NormalizedExternalItem] = []
            clock = asyncio.get_running_loop().time
            until = clock() + CALL_SECONDS
            asked = 0
            for place, address in enumerate(left):
                conditions = self._conditions(state, address, site.pages[address])
                if conditions is not None:
                    long_pause = asked and site.robots.delay > _LONG_PAUSE
                    if asked >= max(page_size, 1) or long_pause or clock() > until:
                        return items, False
                    asked += 1
                    try:
                        item = await self._one(client, site, state, address, conditions)
                    except (ConnectorRateLimitError, ConnectorProviderUnavailableError):
                        if place == 0:
                            raise
                        return items, False
                    if item is not None:
                        items.append(item)
                state["after"] = item_id(address)
        if state["pass"] == "delta":
            listed = {_digest(address) for address in site.pages}
            state["lost"] = state["lost"] or any(page not in listed for page in state["known"])
            state["pass"] = "done"
        return items, True

    async def _site(self, client: WebClient, started: str) -> SiteList:
        """Listed once per run, and again after a restart."""
        fingerprint = self._config.fingerprint()
        remembered = self._memory.sites.get(self._credential, "site")
        if remembered and (remembered.started, remembered.config) == (started, fingerprint):
            return remembered.listed
        listed = await list_site(client, self._config)
        self._memory.sites.put(
            self._credential, "site", RememberedSite(started, fingerprint, listed)
        )
        self._memory.robots.put(self._credential, self._config.host, listed.robots)
        return listed

    @staticmethod
    def _conditions(state: dict[str, Any], address: str, changed: str) -> dict[str, str] | None:
        """Headers that ask for the page only if it changed; None when there is no need to ask."""
        etag = state["known"].get(_digest(address))
        if etag is None or not state["since"]:
            return {}
        since = datetime.fromisoformat(state["since"])
        last = moment(changed)
        if last is not None and last < since - _LASTMOD_MARGIN:
            return None
        # RFC 9110, 13.1.3: the time of the last traversal, by a clock that may differ from ours.
        asked_since = format_datetime(since - _CLOCK_MARGIN, usegmt=True)
        conditions = {"If-Modified-Since": asked_since}
        return {**conditions, "If-None-Match": etag} if etag else conditions

    async def _one(
        self,
        client: WebClient,
        site: SiteList,
        state: dict[str, Any],
        address: str,
        conditions: dict[str, str],
    ) -> NormalizedExternalItem | None:
        # A text from an earlier listing must not outlive this answer.
        self._memory.texts.pop(self._credential, item_id(address))
        await self._memory.page_pause(self._credential, site.robots.delay)
        try:
            result = await read_page(
                client,
                self._config,
                site.robots,
                address,
                listed=site.pages,
                conditions=conditions,
            )
        except ConnectorProviderUnavailableError:
            # One broken page must not stop the others. Several mean that the website is down.
            broken = state["broken"] + 1
            most = max(state["answered"], len(site.pages) // 2)
            if broken >= _MANY_BROKEN and broken > most:
                raise
            if state["failed"] + 1 >= _FAILED_IN_A_ROW:
                await client.get(self._config.at("/robots.txt"), limit=1024, cut=True)
                state["failed"] = -1
            state.update(failed=state["failed"] + 1, broken=broken)
            state["known"].pop(_digest(address), None)
            return None
        state.update(failed=0, answered=state["answered"] + 1)
        if result.outcome is Outcome.same:
            return None
        known = state["known"].pop(_digest(address), None) is not None
        if result.outcome is Outcome.closed:
            state["lost"] = state["lost"] or known
        if result.outcome is not Outcome.read or result.page is None:
            return None
        state["known"][_digest(address)] = result.etag
        return self._item(site, address, result)

    def _item(self, site: SiteList, address: str, result: PageResult) -> NormalizedExternalItem:
        page = result.page
        assert page is not None
        provider_item_id = item_id(address)
        assert provider_item_id is not None  # longer addresses are not listed
        text = document(address, page)
        if len(text) <= _REMEMBERED_TEXT:
            self._memory.texts.put(self._credential, provider_item_id, text)
        return normalize(
            address,
            provider_item_id,
            page,
            listed_change=site.pages[address],
            last_modified=result.last_modified,
            organization_id=self._organization_id,
            connection_id=self._connection_id,
        )


def _digest(address: str) -> str:
    return hashlib.sha256(address.encode()).hexdigest()[:16]
