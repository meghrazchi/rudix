"""Web pages connector: addresses, settings, robots.txt, sitemaps, and the text of a page."""

from __future__ import annotations

import gzip
import json
import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.domains.connectors.providers.web_pages.addresses import (
    address_of,
    canonical,
    host_name,
    item_id,
    last_part,
)
from app.domains.connectors.providers.web_pages.client import UnreadableAnswerError
from app.domains.connectors.providers.web_pages.config import SiteConfig, parse_config
from app.domains.connectors.providers.web_pages.normalizer import normalize
from app.domains.connectors.providers.web_pages.page import HtmlPage, parse_page
from app.domains.connectors.providers.web_pages.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.web_pages.registration import REGISTRATION
from app.domains.connectors.providers.web_pages.robots import page_rules, parse_robots
from app.domains.connectors.providers.web_pages.sitemap import moment, parse_sitemap
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)
from tests.connector_contract import setup_problems
from tests.test_connector_web_pages_fake import HOST, credential

BASE = f"https://{HOST}/docs/start"


def test_registration() -> None:
    assert (PROVIDER_KEY, REGISTRATION.key) == ("web_pages", "web_pages")
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert REGISTRATION.sign_in is not None
    assert [field.name for field in REGISTRATION.sign_in.fields] == ["address"]


# -- addresses -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("link", "path"),
    [
        ("/a", "/a"),
        ("b?x=1#part", "/docs/b?x=1"),
        ("../up", "/up"),
        (f"http://{HOST}/a", "/a"),
        (f"http://{HOST}:80/a", "/a"),
        (f"https://{HOST.upper()}:443", "/"),
        (f"//{HOST}./a", "/a"),
        ("/a?utm_source=x&id=2&gclid=3&", "/a?id=2"),
        ("/%7euser/%c3%bc/ü/100%", "/~user/%C3%BC/%C3%BC/100%25"),
        ("/a?q=what?&r=%2f", "/a?q=what?&r=%2F"),
    ],
)
def test_addresses_have_one_form(link: str, path: str) -> None:
    assert canonical(link, base=BASE, host=HOST) == f"https://{HOST}{path}"


@pytest.mark.parametrize(
    "link",
    [
        "https://other.example.test/a",
        f"https://{HOST}.evil.test/",
        f"https://{HOST}@evil.test/",
        f"https://user:pass@{HOST}/",
        f"https://@{HOST}/",
        f"https://{HOST}:8443/",
        f"http://{HOST}:443/",
        f"https://{HOST}:99999/",
        "https://[::1/",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "mailto:info@example.test",
        "/a b",
        "/a\\b",
        "/a\nb",
        f"https://{HOST}/a/%2e%2e/secret",
        "/" + "a" * 2048,
        "/" + "ü" * 1000,
    ],
)
def test_other_addresses_are_none(link: str) -> None:
    assert canonical(link, base=BASE, host=HOST) is None


def test_host_names() -> None:
    assert host_name("Bücher.example") == "xn--bcher-kva.example"
    assert host_name("a b") is None
    assert host_name("xn--\u0080") is None


def test_ids_hold_the_address() -> None:
    for path in ("/", "/a?b=1", "/%D8%A7%D9%84", "/100%25/%2F"):
        address = f"https://{HOST}{path}"
        found = item_id(address)
        assert found is not None and "/" not in found and HOST not in found
        assert address_of(found) == address
    # A letter of another script takes two bytes, not six characters.
    assert item_id(f"https://{HOST}/" + "%D8%A7" * 300) is not None
    assert item_id(f"https://{HOST}/" + "a" * 1000) is None
    assert address_of("no id!") is None


def test_readable_end_of_an_address() -> None:
    assert last_part(f"https://{HOST}/docs/first-steps_now/?a=1") == "first steps now"
    assert last_part(f"https://{HOST}/") == HOST


# -- settings ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "section", "inside", "outside"),
    [
        (HOST, "/", "/any", None),
        (f"https://{HOST}/docs", "/docs", "/docs/a", "/docs-private"),
        (f"https://{HOST}/docs/", "/docs/", "/docs", "/other"),
        (f"https://{HOST}/docs/index.html", "/docs/", "/docs/b", "/a"),
        (f"https://{HOST}/maps/sitemap.xml", "/", "/any", None),
    ],
)
def test_section_of_an_address(
    address: str, section: str, inside: str, outside: str | None
) -> None:
    config = parse_config(credential(address))
    assert (config.host, config.section, config.max_pages) == (HOST, section, 500)
    assert config.covers(config.at(inside))
    assert outside is None or not config.covers(config.at(outside))
    assert not config.covers("https://other.example.test/docs/a")


def test_settings() -> None:
    config = parse_config(credential(section=" docs/new ", max_pages=99_999))
    assert (config.section, config.max_pages, config.is_sitemap) == ("/docs/new", 2000, True)
    assert parse_config(credential(section="", max_pages=-1)).max_pages == 1
    assert config.fingerprint() != parse_config(credential()).fingerprint()


@pytest.mark.parametrize(
    "address",
    [
        f"http://{HOST}",
        "ftp://example.test",
        "https://localhost/",
        "https://127.0.0.1/",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/",
        "https://[::ffff:10.0.0.1]/",
        f"https://user:pass@{HOST}/",
        f"https://{HOST}:22/",
        f"https://{HOST}:8443/",
        "https://",
        "https://[broken",
        "https://a..b/",
        f"https://{HOST}/a/../b/%2e%2e/c",
    ],
)
def test_addresses_that_are_refused(address: str) -> None:
    with pytest.raises(ConnectorPermissionError) as caught:
        parse_config(credential(address))
    assert HOST not in str(caught.value)


@pytest.mark.parametrize("account", [None, "text", {}, {"address": " "}, {"address": 5}])
def test_no_address(account: object) -> None:
    with pytest.raises(ConnectorAuthError, match="connect again"):
        parse_config({"service_account_json": account})


@pytest.mark.parametrize(
    "settings",
    [
        {"section": "/a?b"},
        {"section": "https://evil.test"},
        {"section": "/../x"},
        {"section": 5},
        {"max_pages": "many"},
    ],
)
def test_settings_that_are_refused(settings: dict[str, object]) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_config(credential(**settings))


# -- robots --------------------------------------------------------------------------------------


def allows(text: str, path: str) -> bool:
    return parse_robots(text.encode()).allows(f"https://{HOST}{path}")


@pytest.mark.parametrize(
    ("rule", "path", "matches"),
    [
        ("/a", "/abc", True),
        ("/a", "/b", False),
        ("/*.php", "/x/index.php?a=1", True),
        ("/*.php$", "/x/index.php", True),
        ("/*.php$", "/x/index.php?a=1", False),
        ("/a$", "/a", True),
        ("/a$", "/ab", False),
        ("/a*b*c", "/a1b2c3", True),
        ("/a*b*c", "/a1c2b3", False),
        ("/a*b*c", "/a1d", False),
        ("/a**c$", "/ac", True),
        ("/ab*b$", "/ab", False),
        ("/%7Ejoe/ü", "/~joe/%C3%BC", True),
        ("/a%2A", "/a*", True),
        ("/a%24", "/a$", True),
        ("*", "/x", True),
    ],
)
def test_robot_rules(rule: str, path: str, matches: bool) -> None:
    assert allows(f"User-agent: *\nDisallow: {rule}", path) is not matches


def test_the_longest_rule_wins_and_a_tie_allows() -> None:
    text = "User-agent: *\nDisallow: /docs\nAllow: /docs/open\nDisallow: /x\nAllow: /x"
    assert not allows(text, "/docs/a")
    assert allows(text, "/docs/open/a")
    assert allows(text, "/x")


def test_groups() -> None:
    rules = parse_robots(
        b"\xef\xbb\xbfUser-agent: other\nUser-Agent: rudixbot/1.0 # us\nDisallow: /a\n"
        b"Crawl-delay: 7\nno rule\nSitemap: https://x/s.xml\n"
        b"Host: x\nUser-agent: *\nDisallow: /\nUser-agent: RudixBot\nDisallow: /b\n"
    )
    assert [rule[0] for rule in rules.rules] == ["/a", "/b"]
    assert (rules.delay, rules.sitemaps) == (7.0, ("https://x/s.xml",))
    # An empty rule forbids nothing and ends the names before it.
    assert allows("User-agent: rudixbot\nDisallow:\nUser-agent: *\nDisallow: /", "/a")
    assert allows("User-agent: other\nDisallow: /", "/a")
    assert allows("<html>not rules</html>", "/a")


@pytest.mark.parametrize(("value", "delay"), [("900", 30.0), ("-1", 0.0), ("nan", 0.0), ("x", 0)])
def test_strange_delays(value: str, delay: float) -> None:
    assert parse_robots(f"User-agent: *\nCrawl-delay: {value}".encode()).delay == delay


def test_too_many_rules_close_the_website() -> None:
    lines = "\n".join(f"Disallow: /{number}" for number in range(5001))
    assert not allows(f"User-agent: *\n{lines}", "/open")


@pytest.mark.parametrize(
    ("headers", "metas", "rules"),
    [
        ([], [], set()),
        (["noindex"], [], {"noindex"}),
        (["NoFollow, max-snippet: 5"], [], {"nofollow"}),
        (["otherbot: noindex, nofollow"], [], set()),
        (["otherbot: noindex, rudixbot: none"], [], {"noindex", "nofollow"}),
        (["unavailable_after: 2030-01-01, noindex"], [], {"noindex"}),
        ([], ["index, NOFOLLOW", "none"], {"noindex", "nofollow"}),
        ([], ["all"], set()),
    ],
)
def test_rules_of_a_page(headers: list[str], metas: list[str], rules: set[str]) -> None:
    assert page_rules(headers, metas) == rules


# -- sitemaps ------------------------------------------------------------------------------------

_URLSET = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
    'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
    "<url><loc> https://a/?x=1&amp;y=2 </loc><lastmod>2026-01-02</lastmod>"
    "<image:image><image:loc>https://a/i.png</image:loc></image:image></url>"
    "<url><loc/></url><other/></urlset>"
)


def test_sitemap() -> None:
    for body in (_URLSET.encode(), b"\n" + _URLSET.encode(), gzip.compress(_URLSET.encode())):
        found = parse_sitemap(body)
        assert not found.is_index
        assert found.entries == (("https://a/?x=1&y=2", "2026-01-02"),)
    index = parse_sitemap(b"<sitemapindex><sitemap><loc>https://a/1</loc></sitemap></sitemapindex>")
    assert index.is_index and index.entries == (("https://a/1", ""),)


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"<html/>",
        _URLSET.encode()[:-20],
        b'<!DOCTYPE x [<!ENTITY a "b">]><urlset><url><loc>&a;</loc></url></urlset>',
        b'<!DOCTYPE x SYSTEM "file:///etc/passwd"><urlset/>',
        b"\x1f\x8bnot gzip",
        gzip.compress(_URLSET.encode())[:-30],
        gzip.compress(b" " * (11 * 1024 * 1024)),
    ],
)
def test_no_sitemap(body: bytes) -> None:
    with pytest.raises(UnreadableAnswerError):
        parse_sitemap(body)


def test_times() -> None:
    assert moment("2026-01-02") == datetime(2026, 1, 2, tzinfo=UTC)
    assert moment("2026-01-02T03:04:05") == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert moment("2026-01-02T03:04:05+02:00") == datetime(2026, 1, 2, 1, 4, 5, tzinfo=UTC)
    assert moment("2026-01") is None
    assert moment("0001-01-01T00:00:00+14:00") is None


# -- pages ---------------------------------------------------------------------------------------


def page_of(body: str | bytes, content_type: str = "text/html; charset=utf-8") -> HtmlPage:
    page = parse_page(body.encode() if isinstance(body, str) else body, content_type)
    assert page is not None
    return page


def test_main_text() -> None:
    page = page_of(
        """<!doctype html><html><head><title> Tents
        &amp; more </title><style>p{}</style></head><body>
        <header>Shop header</header><nav><a href="/">Home</a></nav>
        <main><header><h1>Tents</h1></header><p>Light&nbsp;and  <b>warm</b>.<br>Yes.</p>
        <ul><li>one<li>two</ul>
        <table><tr><th>Size</th><th>Price</th></tr><tr><td>2</td><td>90</td></tr></table>
        <pre>a
  b</pre><!-- a comment --><script>evil()</script>
        <p hidden>h1</p><p aria-hidden="true">h2</p><p style="DISPLAY : none">h3</p>
        <footer>by us</footer></main><footer>Imprint</footer></body></html>"""
    )
    assert page.title == "Tents & more"
    assert page.text == (
        "Tents\n\nLight and warm.\nYes.\n\n- one\n- two\n\nSize | Price\n2 | 90\n\na\nb"
    )


def test_text_without_a_main_part() -> None:
    assert page_of("<body><header>x</header><div>One</div>tail<footer>f</footer>").text == (
        "One\ntail"
    )
    assert page_of("<body>x<article>One</article><aside>y</aside>").text == "One"
    two = "<body><article>One</article><article>Two</article>"
    assert page_of(two).text == "One\nTwo"
    # An empty main part, as pages have that are built by scripts.
    assert page_of("<body><main></main><p>Rest").text == "Rest"
    assert page_of("<body><script>app()</script>").text == ""


def test_facts_of_a_page() -> None:
    page = page_of(
        """<head><base href="/b/"><base href="/c/"><meta name="Robots" content="noindex">
        <meta name="description" content="x"><meta name="rudixbot"></head>
        <a href="/1">1</a><a href="/1">1</a><a>no</a><a rel="nofollow x" href="/2">2</a>
        <h1>Named <i>here</i></h1><input type="PassWord"><input>"""
    )
    assert page.links == ("/1",)
    assert (page.base, page.robots, page.asks_password) == ("/b/", ("noindex", ""), True)
    assert page.title == "Named here"
    assert page_of("<title> </title>text").title == ""
    assert parse_page(b" ", "") is None


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        ("<p>Größe".encode("latin-1"), "text/html; charset=ISO-8859-1"),
        ("<p>Größe".encode(), "text/html"),
        ("<p>Größe".encode("cp1252"), "text/html"),
        ("<p>Größe".encode("cp1252"), "text/html; charset=nonsense"),
        ('<meta charset="latin-1"><p>Größe'.encode("latin-1"), "text/html"),
        ("<p>Größe".encode("utf-8-sig"), "text/html"),
        ("<p>Größe".encode("utf-16"), "text/html"),
        ('<?xml version="1.0" encoding="utf-8"?><p>Größe\x00'.encode(), "text/html"),
    ],
)
def test_encodings(body: bytes, content_type: str) -> None:
    assert page_of(body, content_type).text == "Größe"


def test_item() -> None:
    page = HtmlPage("", "Text", (), "", (), False)
    address = f"https://{HOST}/first-steps"

    def item(page: HtmlPage, changed: str = "", modified: str = "") -> object:
        return normalize(
            address,
            "id",
            page,
            listed_change=changed,
            last_modified=modified,
            organization_id=uuid4(),
            connection_id=uuid4(),
        )

    first = item(page)
    assert (first.title, first.source_url) == ("first steps", address)  # type: ignore[attr-defined]
    assert first.access == ItemAccess.public()  # type: ignore[attr-defined]
    assert first.updated_at.year == 1970  # type: ignore[attr-defined]
    assert item(page, "9999-12-31").updated_at.year == 9999  # type: ignore[attr-defined]
    dated = item(page, "2026-01-02")
    assert dated.updated_at == datetime(2026, 1, 2, tzinfo=UTC)  # type: ignore[attr-defined]
    assert dated.content_hash == first.content_hash  # type: ignore[attr-defined]
    for written in ("Fri, 02 Jan 2026 00:00:00 GMT", "Fri, 02 Jan 2026 00:00:00 -0000"):
        assert item(page, "x", written).updated_at.year == 2026  # type: ignore[attr-defined]


def test_the_registration_is_plain_data() -> None:
    assert "address" in json.dumps(REGISTRATION.model_dump(mode="json"))
    assert isinstance(parse_config(credential()), SiteConfig)


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        (b"<p>a</p><pre>x" + b" " * 300_000 + b"y</pre>", "text/html"),
        (b"<p>" + b"abc" * 500_000 + b"-" + b"a" * 500_000, "text/html; charset=punycode"),
    ],
)
def test_no_page_takes_long(body: bytes, content_type: str) -> None:
    """Both took minutes to hours, and nothing else runs meanwhile."""
    started = time.process_time()
    assert parse_page(body, content_type) is not None
    assert time.process_time() - started < 5
