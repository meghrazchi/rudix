"""One public website with robots.txt, a sitemap in parts, and pages. No key opens it.

The host is an address in numbers: requests go to the checked address of a host, and the
simulated internet has no name service.
"""
# ruff: noqa: RUF012

from __future__ import annotations

from email.utils import format_datetime, parsedate_to_datetime
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape

from app.domains.connectors.providers.web_pages.addresses import item_id
from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route


class OpenDoor(SignInServer):
    """There is no sign-in; the owner can put the website behind one and open it again."""

    active = True

    def secrets(self) -> list[str]:
        return []

    def end_access(self) -> None:
        self.active = False

    def renew(self) -> None:
        self.active = True


class WebPages(Service):
    key = "web_pages"
    docs = (
        "https://www.sitemaps.org/protocol.html",
        "https://www.rfc-editor.org/rfc/rfc9309.html",
        "https://www.rfc-editor.org/rfc/rfc9110.html",
        "https://developers.google.com/search/docs/crawling-indexing/robots-meta-tag",
    )
    pages = 4  # two, two, and one page, and the end
    main_route = "sitemap"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        # A sync notices that a page is gone; the full pass after it asks again and removes it.
        "move": Arrives.second,
        "delete": Arrives.second,
        "access_lost": Arrives.second,
    }
    unsupported = {"refresh": "a public website has no sign-in that could expire"}

    def __init__(self, name: str) -> None:
        self.host = f"93.184.216.{10 + sum(name.encode()) % 200}"
        self.api_hosts = frozenset({self.host})
        self.sign_in = SignIn(
            # Nothing to sign in to: the first page says where the address comes from.
            docs=self.docs[:1],
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: OpenDoor = OpenDoor(name, self.sign_in)
        self.asked_robots = False
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        folder = f"members/{wrong}/" if wrong else ""
        return {"address": f"https://{self.host}/{folder}sitemap.xml"}

    def knows(self, call: Call) -> bool:
        return call.host == self.host

    def is_signed_in(self, call: Call) -> bool:
        return call.host == self.host and self.auth.active

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.headers["host"] == self.host, "the name of the website is missing")
        check(call.headers.get("user-agent", "").startswith("RudixBot/"), "no honest robot name")
        check("cookie" not in call.headers, "a cookie was sent")
        check("authorization" not in call.headers, "a sign-in was sent")
        check(not call.path.startswith("/internal/"), "robots.txt forbids this page")

    def unauthorized(self) -> Answer:
        return Answer(401, html="<h1>Please sign in</h1>")

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(429, headers={"retry-after": str(seconds)})

    # -- the website -----------------------------------------------------------------------

    def seed(self) -> None:
        self.content: dict[str, dict[str, Any]] = {}
        self.first = self._put("/", "Welcome", "We make tents")
        self.second = self._put("/about", "About us", "Founded in a garage")
        self._put("/docs/setup", "Set up a tent", "Find flat ground")
        self._put("/docs/repair", "Repair a tent", "Use the patch")
        self._put("/news?id=1", "News", "A new colour")

    def _id(self, path: str) -> str:
        found = item_id(f"https://{self.host}{path}")
        assert found is not None
        return found

    def _put(
        self, path: str, title: str, text: str, *, expected: bool = True, **fields: Any
    ) -> str:
        text = self.own(text) if expected and hasattr(self, "content") else text
        self.content[path] = {
            "title": title,
            "text": text,
            "changed": self.tick() if hasattr(self, "second") else self.early(),
            **fields,
        }
        if expected:
            self.expected[self._id(path)] = Expect(title, PUBLIC, text=(text,))
        return path

    def add_item(self, title: str, text: str) -> str:
        path = self._put(f"/articles/{quote(title, safe='')}", title, text)
        return self._id(path)

    def edit(self) -> None:
        self._put(self.first, "Welcome", "We make tents and boats")

    def rename(self) -> None:
        self._put(self.first, "Hello", "We make tents")

    def move(self) -> None:
        self._put("/company", "About us", "Founded in a garage")
        self.delete()
        self.content[self.second] = {"location": "/company", "listed": False}

    def delete(self) -> None:
        del self.content[self.second]
        del self.expected[self._id(self.second)]

    def access_lost(self) -> None:
        changed = self.tick()
        self.content[self.second] = {"location": "/login?next=about", "changed": changed}
        self.content["/login?next=about"] = {
            "title": "Sign in",
            "text": '<input type="password">',
            "listed": False,
            "changed": changed,
        }
        del self.expected[self._id(self.second)]

    def add_sparse(self) -> None:
        self._put("/only-text", "", "nothing else is known", changed=None)
        self.expected[self._id("/only-text")] = Expect(
            "only text", PUBLIC, text=(self.own("nothing else is known"),)
        )

    def add_odd(self) -> None:
        self._put("/hidden", "Hidden", '<meta name="robots" content="noindex">', expected=False)
        self._put("/internal/plan", "Plan", "secret", expected=False)
        self._put("/empty", "Empty", "", expected=False)
        self._put("/huge", "Huge", "a" * 6_000_000, expected=False)
        self._put("/table", "Table", "1;2", expected=False, kind="text/csv")
        self._put("/gone", "Gone", "", expected=False, status=410)
        self._put("/broken", "Broken", "", expected=False, status=500)

    # -- answers ---------------------------------------------------------------------------

    @route("GET", "/robots.txt")
    def _robots(self, call: Call) -> Answer:
        self.asked_robots = True
        lines = ("User-agent: *", "Disallow: /internal/", f"Sitemap: https://{self.host}/x.xml")
        return Answer(200, text="\n".join(lines))

    @route("GET", "/members/{rest:path}")
    def _members(self, call: Call, rest: str) -> Answer:
        return self.unauthorized()

    @route("GET", "/sitemap.xml")
    def _sitemap(self, call: Call) -> Answer:
        check(self.asked_robots, "robots.txt comes first")
        parts = ["sitemap-1.xml", "sitemap-2.xml"]
        if self.paging.quirk == "endless":
            parts.insert(0, "sitemap.xml")
        if self.paging.quirk == "empty_page":
            parts.insert(0, "sitemap-0.xml")
        self.paging.quirk_used |= self.paging.quirk in ("endless", "empty_page")
        entries = "".join(
            f"<sitemap><loc>https://{self.host}/{part}</loc></sitemap>" for part in parts
        )
        return self._xml("sitemapindex", entries)

    @route("GET", "/sitemap-{part}.xml")
    def _listed(self, call: Call, part: str) -> Answer:
        shown = [path for path, page in self.content.items() if page.get("listed", True)]
        shown = {"0": [], "1": shown[:3], "2": shown[3:]}[part]
        if part == "2" and self.paging.quirk == "repeated_item":
            self.paging.quirk_used = True
            shown = [self.first, *shown]
        entries = ""
        for path in shown:
            changed = self.content[path].get("changed")
            entries += f"<url><loc>{escape(f'https://{self.host}{path}')}</loc>"
            entries += f"<lastmod>{iso(changed)}</lastmod></url>" if changed else "</url>"
        return self._xml("urlset", entries)

    @staticmethod
    def _xml(kind: str, entries: str) -> Answer:
        space = "http://www.sitemaps.org/schemas/sitemap/0.9"
        body = f'<?xml version="1.0" encoding="UTF-8"?>\n<{kind} xmlns="{space}">{entries}</{kind}>'
        return Answer(200, headers={"content-type": "application/xml"}, content=body.encode())

    @route("GET", "/", optional=("id", "next"))
    @route("GET", "/{path:path}", optional=("id", "next"))
    def _page(self, call: Call, path: str = "") -> Answer:
        page = self.content.get(call.request.url.raw_path.decode())
        if page is None:
            return Answer(404, html="<h1>Not found</h1>")
        if "location" in page:
            return Answer(302, headers={"location": page["location"]})
        headers = {"content-type": page.get("kind", "text/html; charset=utf-8")}
        if changed := page["changed"]:
            since = call.headers.get("if-modified-since")
            etag = f'"{abs(hash((page["title"], page["text"])))}"'
            headers |= {"etag": etag, "last-modified": format_datetime(changed, usegmt=True)}
            if tags := call.headers.get("if-none-match"):
                if tags == etag:
                    return Answer(304, headers=headers)
            elif since and changed <= parsedate_to_datetime(since):
                return Answer(304, headers=headers)
        title = f"<title>{escape(page['title'])}</title>" if page["title"] else ""
        body = (
            f"<!doctype html><html><head>{title}<script>track()</script></head><body>"
            f"<nav><a href='/'>Home</a></nav><main><p>{page['text']}</p></main>"
            "<footer>Imprint</footer></body></html>"
        )
        return Answer(page.get("status", 200), headers=headers, content=body.encode())


SIMULATION = WebPages
