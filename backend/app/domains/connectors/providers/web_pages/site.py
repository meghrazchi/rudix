"""Which pages a website has, and reading one of them, within its robots.txt."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from enum import StrEnum
from urllib.parse import urljoin

from app.domains.connectors.providers.web_pages.addresses import canonical, item_id, path_of
from app.domains.connectors.providers.web_pages.client import (
    ElsewhereError,
    UnreadableAnswerError,
    WebAnswer,
    WebClient,
)
from app.domains.connectors.providers.web_pages.config import SiteConfig
from app.domains.connectors.providers.web_pages.page import HtmlPage, parse_page
from app.domains.connectors.providers.web_pages.robots import (
    MAX_ROBOTS_BYTES,
    RobotsRules,
    page_rules,
    parse_robots,
)
from app.domains.connectors.providers.web_pages.sitemap import (
    MAX_SITEMAP_BYTES,
    SitemapFile,
    parse_sitemap,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

_MAX_PAGE_BYTES = 5 * 1024 * 1024
_MAX_SITEMAPS = 50
_MAX_DEPTH = 3
_ENTRIES_AT_ONCE = 100
# Everything before the first page: robots.txt, sitemaps, or the start page.
_LISTING_SECONDS = 120.0
_HTML = frozenset({"text/html", "application/xhtml+xml"})
_ETAG_LENGTH = 100
# Answers that say something about the page, and not only about this request.
_CLOSED = frozenset({401, 403, 404, 410, 451})
_FILES = (
    ".pdf .doc .docx .xls .xlsx .ppt .pptx .csv .json .xml .rss .zip .gz .tar .rar .7z .exe .dmg "
    ".jpg .jpeg .png .gif .webp .avif .svg .ico .bmp .tif .tiff .mp3 .mp4 .m4a .m4v .mov .avi "
    ".webm .ogg .wav .css .js .mjs .woff .woff2 .ttf .eot"
)
_NO_PAGES = tuple(_FILES.split())


class Outcome(StrEnum):
    read = "read"
    # The page did not change since the time or version that was named.
    same = "same"
    # The website says that nobody, or no search, should have this page.
    closed = "closed"
    # Too large, damaged, or without text: it may well be there.
    unclear = "unclear"


@dataclass(frozen=True)
class PageResult:
    outcome: Outcome
    page: HtmlPage | None = None
    # Where it was read from, after redirects.
    address: str = ""
    etag: str = ""
    last_modified: str = ""
    asks_sign_in: bool = False


@dataclass(frozen=True)
class SiteList:
    robots: RobotsRules
    # Canonical address -> lastmod as written.
    pages: dict[str, str] = field(default_factory=dict)
    # A page that is missing here is not one of the website any more. Not so for links of one
    # page, or when a part of the sitemap was missing.
    complete: bool = False


async def load_robots(client: WebClient, config: SiteConfig) -> RobotsRules:
    """RFC 9309, 2.3.1: without a robots.txt everything may be read; when the server fails,
    nothing may, so that error goes on to the caller."""
    try:
        answer = await client.get(config.at("/robots.txt"), limit=MAX_ROBOTS_BYTES, cut=True)
    except ElsewhereError as exc:
        raise ConnectorPermissionError(
            "The website forwards to another address; connect with that address"
        ) from exc
    except UnreadableAnswerError as exc:
        raise ConnectorProviderUnavailableError("The rules for robots cannot be read") from exc
    return parse_robots(answer.body) if answer.status == 200 else RobotsRules()


async def read_page(
    client: WebClient,
    config: SiteConfig,
    robots: RobotsRules,
    address: str,
    *,
    listed: dict[str, str] | None = None,
    conditions: dict[str, str] | None = None,
) -> PageResult:
    """One page. Outages and limits raise."""

    def may_read(target: str) -> bool:
        return config.covers(target) and robots.allows(target)

    if not may_read(address):
        return PageResult(Outcome.closed)
    try:
        answer = await client.get(
            address, limit=_MAX_PAGE_BYTES, conditions=conditions, may_read=may_read
        )
    except ElsewhereError:
        return PageResult(Outcome.closed)
    except UnreadableAnswerError:
        return PageResult(Outcome.unclear)
    if answer.status == 304 and conditions:
        return PageResult(Outcome.same)
    if answer.status != 200:
        outcome = Outcome.closed if answer.status in _CLOSED else Outcome.unclear
        return PageResult(outcome, asks_sign_in=answer.status == 401)
    if answer.redirected and _is_other_page(answer.address, address, listed or {}):
        return PageResult(Outcome.closed)
    return _result(answer)


def _is_other_page(found: str, asked: str, listed: dict[str, str]) -> bool:
    """Forwarded to a page that is synced itself, or, as removed pages often are, to the first."""
    return found != asked and (found in listed or path_of(found) == "/")


def _result(answer: WebAnswer) -> PageResult:
    content_type = answer.headers.get("content-type", "text/html")
    if content_type.partition(";")[0].strip().lower() not in _HTML:
        return PageResult(Outcome.closed)
    page = parse_page(answer.body, content_type)
    if page is None:
        return PageResult(Outcome.unclear)
    if answer.redirected and page.asks_password:
        return PageResult(Outcome.closed, asks_sign_in=True)
    asked = page_rules(answer.headers.get_list("x-robots-tag"), page.robots)
    if "nofollow" in asked:
        page = replace(page, links=())
    outcome = Outcome.read if page.text else Outcome.unclear
    if "noindex" in asked:
        outcome = Outcome.closed
    etag = answer.headers.get("etag", "")
    return PageResult(
        outcome,
        page,
        address=answer.address,
        # It is sent back in a header, which takes ASCII only.
        etag=etag if len(etag) <= _ETAG_LENGTH and etag.isascii() else "",
        last_modified=answer.headers.get("last-modified", ""),
    )


async def list_site(client: WebClient, config: SiteConfig) -> SiteList:
    """The pages of the sitemap, or of the links of the start page when there is none.

    An error instead of a short list: a missing page would be taken for a removed one.
    """
    try:
        async with asyncio.timeout(_LISTING_SECONDS):
            robots = await load_robots(client, config)
            if not robots.allows(config.address):
                raise ConnectorPermissionError(
                    "The website does not allow robots to read this address (robots.txt)"
                )
            found = await _Lister(client, config, robots).run()
    except TimeoutError as exc:
        raise ConnectorProviderUnavailableError("The website is too slow to be listed") from exc
    if not found.pages:
        raise ConnectorPermissionError(
            "The website lists no page that Rudix may read. Nothing was removed."
        )
    return found


class _Lister:
    def __init__(self, client: WebClient, config: SiteConfig, robots: RobotsRules) -> None:
        self.client = client
        self.config = config
        self.robots = robots
        self.pages: dict[str, str] = {}
        self.complete = True

    async def run(self) -> SiteList:
        config = self.config
        if config.is_sitemap:
            await self._read_all([config.address], needed=True)
            return SiteList(self.robots, self.pages, self.complete)
        named = self._own_files(self.robots.sitemaps, config.at("/"))
        await self._read_all(named or [config.at("/sitemap.xml")], needed=False)
        if self.pages:
            return SiteList(self.robots, self.pages, self.complete)
        await self._read_links()
        return SiteList(self.robots, self.pages, complete=False)

    async def _read_all(self, first: list[str], *, needed: bool) -> None:
        """All sitemaps, in the order they are named, until there are enough pages."""
        waiting = deque((address, 1) for address in first)
        seen: set[str] = set()
        while waiting and len(self.pages) < self.config.max_pages:
            address, depth = waiting.popleft()
            if address in seen:
                continue
            if len(seen) == _MAX_SITEMAPS or depth > _MAX_DEPTH:
                raise ConnectorPermissionError(
                    "The sitemap has too many parts; connect with the address of one of them"
                )
            seen.add(address)
            file = await self._read_file(address, needed=needed and depth == 1)
            if file is None:
                self.complete = False
            elif file.is_index:
                inner = self._own_files([written for written, _ in file.entries], address)
                waiting.extendleft((part, depth + 1) for part in reversed(inner))
            else:
                await self._take(file.entries, address)

    def _own_files(self, written: Iterable[str], base: str) -> list[str]:
        """Sitemaps on the chosen host. One on another host is not read, but it can name pages
        of this one, so the list is not complete without it."""
        found = [canonical(link, base=base, host=self.config.host) for link in written]
        self.complete = self.complete and None not in found
        return [address for address in found if address]

    async def _read_file(self, address: str, *, needed: bool) -> SitemapFile | None:
        """None when it does not exist, or is not a sitemap at a place that was only a guess."""
        guessed = not needed and not self.robots.sitemaps and address.endswith("/sitemap.xml")
        try:
            if not self.robots.allows(address):
                return None
            answer = await self.client.get(
                address, limit=MAX_SITEMAP_BYTES, may_read=self.robots.allows
            )
            if answer.status == 200:
                return parse_sitemap(answer.body)
        except ElsewhereError as exc:
            if needed:
                raise ConnectorPermissionError("The sitemap forwards to another address") from exc
            return None
        except UnreadableAnswerError as exc:
            if guessed:
                return None
            raise ConnectorProviderUnavailableError(
                "The website sent no readable sitemap. Nothing was removed."
            ) from exc
        if needed:
            _refused(answer.status)
        return None

    async def _take(self, entries: tuple[tuple[str, str], ...], base: str) -> None:
        for number, (written, changed) in enumerate(entries):
            if number % _ENTRIES_AT_ONCE == 0:
                # Many entries times many rules take long; this lets the time limit end it.
                await asyncio.sleep(0)
            address = canonical(written, base=base, host=self.config.host)
            if address is None or not self._is_page(address):
                continue
            self.pages.setdefault(address, changed)
            if len(self.pages) == self.config.max_pages:
                return

    def _is_page(self, address: str) -> bool:
        path = path_of(address).partition("?")[0].lower()
        return (
            not path.endswith(_NO_PAGES)
            and self.config.covers(address)
            and self.robots.allows(address)
            and item_id(address) is not None
        )

    async def _read_links(self) -> None:
        """The start page and the pages it links to; links of those are not followed."""
        start = self.config.address
        found = await read_page(self.client, self.config, self.robots, start)
        if found.asks_sign_in:
            _refused(401)
        if found.page is None:
            raise ConnectorPermissionError(
                "There is no page to read at this address, or it forwards to another address. "
                "Nothing was removed."
            )
        try:
            base = urljoin(found.address, found.page.base)
        except ValueError:
            base = found.address
        await self._take(((start, ""), *((link, "") for link in found.page.links)), base)


def _refused(status: int) -> None:
    if status == 401:
        raise ConnectorAuthError(
            "The website refused to show this address without a sign-in; connect again with a "
            "public address"
        )
    raise ConnectorPermissionError(
        f"The website has nothing to read at this address (status {status}). Nothing was removed."
    )
