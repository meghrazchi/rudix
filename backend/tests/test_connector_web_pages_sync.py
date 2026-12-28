"""Web pages connector: listing, changes, removed pages, and trouble, without the engine."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.web_pages import site as site_module
from app.domains.connectors.providers.web_pages import walk as walk_module
from app.domains.connectors.providers.web_pages.addresses import item_id
from app.domains.connectors.providers.web_pages.robots import RobotsRules
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    MissingItem,
)
from tests.test_connector_web_pages_fake import (
    CONNECTION,
    HOST,
    ORG,
    Website,
    credential,
    delta_page,
    forward,
    full_page,
    full_pass,
    html,
    sitemap,
)

DOWN = httpx.Response(500)
SLEEP = asyncio.sleep  # the pretend website replaces it
SIGN_IN = html("<input type=password>Sign in")


@pytest.fixture
def website(monkeypatch: pytest.MonkeyPatch) -> Website:
    """Three pages in a sitemap."""
    found = Website(monkeypatch)
    found.replies = {
        "/sitemap.xml": sitemap("/a", ("/b", "2020-01-01"), "/c"),
        "/a": html("Text a", title="A"),
        "/b": html("Text b", title="B", etag='"b1"'),
        "/c": html("Text c", title="C"),
    }
    return found


def ident(path: str) -> str:
    found = item_id(f"https://{HOST}{path}")
    assert found is not None
    return found


def titles(items: list[Any]) -> list[str]:
    return [item.title for item in items]


async def gone(adapter: Any, cred: dict[str, Any], *paths: str) -> set[str]:
    asked = [MissingItem(ident(path), "wiki_page") for path in paths]
    found = await adapter.find_gone(items=asked, provider_source_id=None, decrypted_credential=cred)
    return {path for path in paths if ident(path) in found}


async def read(adapter: Any, cred: dict[str, Any], path: str) -> Any:
    return await adapter.download_file_content(
        provider_item_id=ident(path), mime_type=None, decrypted_credential=cred
    )


async def test_contract(website: Website) -> None:
    await run_adapter_contract_suite(
        website.adapter(),
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )
    with pytest.raises(ConnectorPermissionError, match="separate sources"):
        await website.adapter().list_items(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id="x",
            decrypted_credential=credential(),
            cursor={},
            page_size=1,
        )


async def test_full_pass_then_changes(website: Website) -> None:
    adapter, cred = website.adapter(), credential()
    items, cursor = await full_pass(adapter, cred, size=2)
    assert titles(items) == ["A", "B", "C"]
    assert HOST not in str(cursor) and "Text" not in str(cursor)
    assert len(cursor["known"]) == 3
    # The text comes from the listing, once; later the page is read again.
    before = len(website.requests)
    assert await read(adapter, cred, "/a") == (b"A\n\nText a\n", "page.txt", "text/plain")
    assert len(website.requests) == before
    assert await read(adapter, cred, "/a") == (b"A\n\nText a\n", "page.txt", "text/plain")
    assert len(website.requests) == before + 1

    website.requests.clear()
    website.replies["/a"] = html("Text a2", title="A")
    website.replies["/c"] = httpx.Response(304)
    website.replies["/sitemap.xml"] = sitemap("/a", ("/b", "2020-01-01"), "/c", "/d")
    website.replies["/d"] = html("Text d", title="D")
    page = await delta_page(adapter, cred, cursor)
    assert [(d.item.title, d.is_deleted) for d in page.items] == [("A", False), ("D", False)]
    assert not page.has_more and not page.full_pass_needed
    # ``lastmod`` of the known page b is old, so it is not asked for.
    assert website.asked == ["/robots.txt", "/sitemap.xml", "/a", "/c", "/d"]
    asked = {request.url.path: request.headers for request in website.requests}
    assert "if-modified-since" in asked["/a"] and "if-modified-since" not in asked["/d"]

    website.replies["/sitemap.xml"] = sitemap("/a", "/b", "/c", "/d")
    website.requests.clear()
    again = await delta_page(adapter, cred, page.next_cursor, size=1)
    assert again.has_more and [d.item.title for d in again.items] == ["A"]
    again = await delta_page(adapter, cred, again.next_cursor)
    assert [d.item.title for d in again.items] == ["B", "D"]
    assert website.requests[3].headers["if-none-match"] == '"b1"'
    assert website.asked.count("/sitemap.xml") == 1


async def test_the_same_page_has_the_same_hash(website: Website) -> None:
    first, _ = await full_pass(website.adapter(), credential())
    website.replies["/a"] = html("<div><p>Text a</div>", title="A", etag='"new"')
    second, _ = await full_pass(website.adapter(), credential())
    assert [i.content_hash for i in first] == [i.content_hash for i in second]


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(404),
        httpx.Response(410),
        httpx.Response(401),
        httpx.Response(403),
        forward("/login?next=c"),
        forward("https://sso.example.test/"),
        forward("/a"),
        forward("/"),
        html("x", head='<meta name="robots" content="noindex">'),
        html("x", **{"x-robots-tag": "none"}),
        httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"}),
    ],
)
async def test_a_page_that_is_closed_or_gone(website: Website, reply: httpx.Response) -> None:
    adapter, cred = website.adapter(), credential()
    website.replies |= {"/login?next=c": SIGN_IN, "/": html("Home")}
    _, cursor = await full_pass(adapter, cred)
    website.replies["/c"] = reply
    page = await delta_page(adapter, cred, cursor)
    # A change list never removes; the full pass after it does, page by page.
    assert page.full_pass_needed and not any(d.is_deleted for d in page.items)
    items, _ = await full_pass(adapter, cred)
    assert titles(items) == ["A", "B"]
    assert await gone(adapter, cred, "/c") == {"/c"}
    with pytest.raises(ConnectorContentError):
        await read(adapter, cred, "/c")


async def test_a_page_that_is_not_listed_any_more(website: Website) -> None:
    adapter, cred = website.adapter(), credential()
    _, cursor = await full_pass(adapter, cred)
    website.replies["/sitemap.xml"] = sitemap("/a", "/b")
    assert (await delta_page(adapter, cred, cursor)).full_pass_needed
    assert await gone(website.adapter(), cred, "/a", "/c") == {"/c"}


async def test_unclear_pages_are_kept(website: Website) -> None:
    adapter, cred = website.adapter(), credential()
    website.replies |= {"/a": DOWN, "/c": html("a" * 6_000_000)}
    website.replies["/b"] = html("<script>app()</script>")
    website.replies["/sitemap.xml"] = sitemap("/a", "/b", "/c", "/d", "/e", "/f")
    website.replies["/f"] = httpx.Response(406)
    website.replies["/d"] = httpx.Response(200, content=b" ")
    website.replies["/e"] = html("Text e", title="E")
    items, _ = await full_pass(adapter, cred)
    assert titles(items) == ["E"]
    assert await gone(adapter, cred, "/a", "/b", "/c", "/d", "/f") == set()
    # Another host, no address at all, and a page outside of the section.
    other = credential(section="/docs")
    ids = [MissingItem(i, "wiki_page") for i in (ident("/a"), "!", "ZXZpbC50ZXN0Lw")]
    website.replies["/sitemap.xml"] = sitemap("/docs/a")
    found = await adapter.find_gone(items=ids, provider_source_id=None, decrypted_credential=other)
    assert found == {item.provider_item_id for item in ids}
    assert await read(adapter, other, "/a") is None


async def test_asking_about_pages_ends_in_time(
    website: Website, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, cred = website.adapter(), credential()
    await full_pass(adapter, cred)
    website.replies["/a"] = httpx.Response(404)
    monkeypatch.setattr("app.domains.connectors.providers.web_pages.adapter.CALL_SECONDS", -1)
    assert await gone(adapter, cred, "/a") == set()


async def test_nothing_readable_removes_nothing(website: Website) -> None:
    cred = credential()
    for path in ("/a", "/b", "/c"):
        website.replies[path] = httpx.Response(404)
    with pytest.raises(ConnectorPermissionError, match="Nothing was removed"):
        await full_pass(website.adapter(), cred)
    website.replies["/sitemap.xml"] = sitemap()
    with pytest.raises(ConnectorPermissionError, match="Nothing was removed"):
        await full_pass(website.adapter(), cred)


async def test_the_website_goes_down_in_the_middle(website: Website) -> None:
    """Two broken pages are passed over; with the third the website itself is asked."""
    adapter, cred = website.adapter(), credential()
    paths = [f"/p{number}" for number in range(4)]
    website.replies["/sitemap.xml"] = sitemap("/a", *paths)

    def down(request: httpx.Request) -> httpx.Response:
        website.replies["/robots.txt"] = DOWN
        return httpx.Response(500)

    website.replies |= dict.fromkeys(paths, down)
    page = await full_page(adapter, cred, {})
    assert titles(page.items) == ["A"] and page.has_more
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_page(adapter, cred, page.next_cursor)
    # It is back: the run goes on with the page that failed.
    website.replies |= dict.fromkeys(paths, html("Text", title="P"))
    website.replies["/robots.txt"] = httpx.Response(404)
    page = await full_page(adapter, cred, page.next_cursor)
    assert titles(page.items) == ["P", "P"]


async def test_many_broken_pages_are_an_outage(website: Website) -> None:
    adapter, cred = website.adapter(), credential()
    paths = [f"/p{number:02}" for number in range(12)]
    website.replies["/sitemap.xml"] = sitemap(*paths)
    website.replies |= dict.fromkeys(paths, DOWN)
    page = await full_page(adapter, cred, {})
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_page(adapter, cred, page.next_cursor)


async def test_one_broken_folder_does_not_stop_the_rest(website: Website) -> None:
    broken = [f"/a/{number:02}" for number in range(12)]
    good = [f"/b/{number:02}" for number in range(15)]
    website.replies["/sitemap.xml"] = sitemap(*broken, *good)
    website.replies |= dict.fromkeys(broken, DOWN) | dict.fromkeys(good, html("Text", title="G"))
    adapter, cred = website.adapter(), credential()
    items, _ = await full_pass(adapter, cred)
    assert len(items) == 15
    assert await gone(adapter, cred, *broken) == set()


async def test_a_version_that_does_not_fit_into_a_header(website: Website) -> None:
    """Sent back as it is, it would end every later sync."""

    def reply(request: httpx.Request) -> httpx.Response:
        head = [(b"content-type", b"text/html"), (b"etag", '"\u00e9"'.encode())]
        return httpx.Response(200, headers=head, content=b"<p>Text a</p>")

    website.replies["/a"] = reply
    adapter, cred = website.adapter(), credential()
    _, cursor = await full_pass(adapter, cred)
    page = await delta_page(adapter, cred, cursor)
    assert len(page.items) == 2 and not page.has_more


async def test_a_limit_keeps_what_was_read(website: Website) -> None:
    adapter, cred = website.adapter(), credential()
    website.replies["/b"] = httpx.Response(429, headers={"retry-after": "9"})
    page = await full_page(adapter, cred, {})
    assert titles(page.items) == ["A"]
    with pytest.raises(ConnectorRateLimitError):
        await full_page(adapter, cred, page.next_cursor)


async def test_cursors_of_other_settings(website: Website) -> None:
    adapter, cred = website.adapter(), credential()
    first = await full_page(adapter, cred, {}, 1)
    fewer = credential(max_pages=2)
    assert titles((await full_page(adapter, fewer, first.next_cursor)).items) == ["A", "B"]
    assert (await delta_page(adapter, fewer, first.next_cursor)).full_pass_needed
    # A full pass that never ended is no start for changes.
    assert (await delta_page(adapter, cred, first.next_cursor)).full_pass_needed
    await full_pass(adapter, cred)
    website.replies["/sitemap.xml"] = sitemap("/a")
    await full_pass(adapter, cred)


async def test_pauses(website: Website, monkeypatch: pytest.MonkeyPatch) -> None:
    website.replies["/robots.txt"] = httpx.Response(200, text="User-agent: *\nCrawl-delay: 20")
    adapter, cred = website.adapter(), credential()
    page = await full_page(adapter, cred, {})
    # With a long pause a call reads one page.
    assert titles(page.items) == ["A"]
    assert website.waited and max(website.waited) <= 0.5
    page = await full_page(adapter, cred, page.next_cursor)
    assert titles(page.items) == ["B"]
    assert 19 < max(website.waited) <= 20
    website.replies["/robots.txt"] = httpx.Response(404)
    monkeypatch.setattr(walk_module, "CALL_SECONDS", -1)
    page = await full_page(website.adapter(), cred, {})
    assert page.items == [] or len(page.items) == 1


async def test_large_text_is_read_again(website: Website) -> None:
    website.replies["/a"] = html("word " * 60_000, title="A")
    adapter, cred = website.adapter(), credential()
    await full_pass(adapter, cred)
    before = len(website.requests)
    assert len((await read(adapter, cred, "/a"))[0]) > 200_000
    assert len(website.requests) == before + 1


async def test_a_download_after_a_restart_follows_the_rules(website: Website) -> None:
    website.replies["/robots.txt"] = httpx.Response(200, text="User-agent: *\nDisallow: /a")
    with pytest.raises(ConnectorContentError):
        await read(website.adapter(), credential(), "/a")
    assert website.asked == ["/robots.txt"]


# -- finding the pages ------------------------------------------------------------------------------


async def listed(website: Website, address: str = f"https://{HOST}/", **settings: Any) -> list[str]:
    items, _ = await full_pass(website.adapter(), credential(address, **settings))
    return titles(items)


async def test_sitemap_of_a_website(website: Website) -> None:
    assert await listed(website) == ["A", "B", "C"]
    website.replies["/robots.txt"] = httpx.Response(
        200,
        text=f"Sitemap: https://{HOST}/one.xml\nSitemap: https://evil.test/x.xml\n"
        "User-agent: *\nDisallow: /b",
    )
    website.replies["/one.xml"] = sitemap("/two.xml", "https://evil.test/", "/one.xml", index=True)
    website.replies["/two.xml"] = sitemap(
        "/a", "/b", "/c", "/c.PDF", "https://evil.test/z", f"/{'x' * 900}"
    )
    website.requests.clear()
    assert await listed(website) == ["A", "C"]
    assert {request.headers["host"] for request in website.requests} == {HOST}
    assert "/sitemap.xml" not in website.asked and "/b" not in website.asked
    assert await listed(website, max_pages=1) == ["A"]
    assert await listed(website, section="/c") == ["C"]


async def test_links_of_the_start_page(website: Website) -> None:
    del website.replies["/sitemap.xml"]
    website.replies["/start/"] = html(
        '<a href="one">1</a><a href="/a">out</a><a href="one#x">1</a>'
        '<a href="https://evil.test/">e</a><a href="three.zip">z</a>',
        title="Start",
    )
    website.replies["/start/one"] = html('<a href="two">deeper</a>', title="One")
    start = f"https://{HOST}/start/"
    assert await listed(website, start) == ["Start", "One"]
    # A page that is not linked any more is only removed when it is gone itself.
    adapter, cred = website.adapter(), credential(start)
    website.replies["/start/old"] = html("Still there")
    assert await gone(adapter, cred, "/start/old", "/start/older") == {"/start/older"}
    website.replies["/start/"] = html(
        '<a href="one">1</a>', title="Start", head='<meta name="robots" content="nofollow">'
    )
    assert await listed(website, start) == ["Start"]
    website.replies["/start/"] = html(
        '<a href="one">1</a>', head='<meta name="robots" content="noindex">'
    )
    assert await listed(website, start) == ["One"]


async def test_a_sitemap_that_is_only_a_guess(website: Website) -> None:
    """Many websites answer every address with their first page."""
    website.replies["/"] = website.replies["/sitemap.xml"] = html("Home", title="Home")
    assert await listed(website) == ["Home"]
    website.replies["/sitemap.xml"] = forward("https://evil.test/")
    assert await listed(website) == ["Home"]
    website.replies["/robots.txt"] = httpx.Response(200, text="User-agent: *\nDisallow: /s")
    assert await listed(website) == ["Home"]


async def test_a_missing_part_leaves_its_pages(website: Website) -> None:
    website.replies["/sitemap.xml"] = sitemap("/one.xml", "/two.xml", index=True)
    website.replies["/one.xml"] = sitemap("/a")
    adapter, cred = website.adapter(), credential()
    items, _ = await full_pass(adapter, cred)
    assert titles(items) == ["A"]
    assert await gone(adapter, cred, "/b", "/x") == {"/x"}


async def test_a_part_on_another_host_leaves_its_pages(website: Website) -> None:
    """It is not read, but it can name pages of this website."""
    website.replies["/b"] = html("Still there")
    cred = credential()
    website.replies["/sitemap.xml"] = sitemap("/one.xml", "https://files.test/two.xml", index=True)
    website.replies["/one.xml"] = sitemap("/a")
    assert await gone(website.adapter(), cred, "/b", "/x") == {"/x"}
    website.replies["/robots.txt"] = httpx.Response(
        200, text=f"Sitemap: https://{HOST}/one.xml\nSitemap: https://files.test/two.xml"
    )
    whole = credential(f"https://{HOST}/")
    assert await gone(website.adapter(), whole, "/b", "/x") == {"/x"}


async def test_a_start_page_with_a_broken_base(website: Website) -> None:
    website.replies["/start/"] = html(
        '<a href="one">1</a>', title="Start", head='<base href="http://[broken">'
    )
    website.replies["/start/one"] = html("Text", title="One")
    del website.replies["/sitemap.xml"]
    assert await listed(website, f"https://{HOST}/start/") == ["Start", "One"]


async def test_many_entries_and_rules_end_in_time(
    website: Website, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(self: RobotsRules, address: str) -> bool:
        time.sleep(0.001)
        return "/no/" not in address

    website.replies["/sitemap.xml"] = sitemap(*(f"/no/{number}" for number in range(1000)))
    monkeypatch.setattr(RobotsRules, "allows", slow)
    monkeypatch.setattr(asyncio, "sleep", SLEEP)
    monkeypatch.setattr(walk_module, "_PAUSE", 0.0)
    monkeypatch.setattr(site_module, "_LISTING_SECONDS", 0.3)
    with pytest.raises(ConnectorProviderUnavailableError, match="too slow"):
        await full_pass(website.adapter(), credential())


@pytest.mark.parametrize(
    ("replies", "error", "text"),
    [
        ({"/sitemap.xml": httpx.Response(401)}, ConnectorAuthError, "refused"),
        ({"/sitemap.xml": httpx.Response(404)}, ConnectorPermissionError, "404"),
        ({"/sitemap.xml": forward("https://evil.test/")}, ConnectorPermissionError, "forwards"),
        ({"/sitemap.xml": html("Busy")}, ConnectorProviderUnavailableError, "sitemap"),
        ({"/robots.txt": DOWN}, ConnectorProviderUnavailableError, "500"),
        (
            {"/robots.txt": httpx.Response(200, text="User-agent: *\nDisallow: /")},
            ConnectorPermissionError,
            "robots",
        ),
        ({"/robots.txt": forward("https://b.test/")}, ConnectorPermissionError, "forwards"),
        (
            {
                "/robots.txt": lambda _: httpx.Response(
                    200, headers={"content-encoding": "br"}, stream=httpx.ByteStream(b"x")
                )
            },
            ConnectorProviderUnavailableError,
            "rules",
        ),
        (
            {"/sitemap.xml": sitemap(*(f"/{n}.xml" for n in range(60)), index=True)},
            ConnectorPermissionError,
            "too many parts",
        ),
    ],
)
async def test_a_sitemap_that_cannot_be_read(
    website: Website, replies: dict[str, Any], error: type[Exception], text: str
) -> None:
    website.replies |= replies
    with pytest.raises(error, match=text) as caught:
        await full_pass(website.adapter(), credential())
    assert HOST not in str(caught.value) and "evil" not in str(caught.value)


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (forward("/login"), ConnectorAuthError),
        (httpx.Response(404), ConnectorPermissionError),
        (forward("https://evil.test/"), ConnectorPermissionError),
    ],
)
async def test_a_start_page_that_cannot_be_read(
    website: Website, reply: httpx.Response, error: type[Exception]
) -> None:
    website.replies = {"/": reply, "/login": SIGN_IN}
    with pytest.raises(error):
        await listed(website)


async def test_a_listing_that_takes_too_long(
    website: Website, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow(*_: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(site_module, "_LISTING_SECONDS", 0.02)
    monkeypatch.setattr(site_module, "load_robots", slow)
    with pytest.raises(ConnectorProviderUnavailableError, match="too slow"):
        await listed(website)
