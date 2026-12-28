"""One Contentful space, read with a Content Delivery API key instead of a browser sign-in."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://www.contentful.com/developers/docs/references"
_CDA = f"{_API}/content-delivery-api"
FILES = "assets.ctfassets.net"
_ENV = "/spaces/{space}/environments/{environment}"
_LOCALES = [
    {"code": "en-US", "name": "English", "default": True, "fallbackCode": None},
    {"code": "de-DE", "name": "German", "default": False, "fallbackCode": "en-US"},
]


def _field(key: str, name: str, kind: str) -> dict[str, Any]:
    return {"id": key, "name": name, "type": kind, "localized": False, "required": False}


def _type(key: str, name: str, display: str, *fields: dict[str, Any]) -> dict[str, Any]:
    return {
        "sys": {"type": "ContentType", "id": key},
        "name": name,
        "displayField": display,
        "fields": list(fields),
    }


_TYPES = [
    _type(
        "faq",
        "Question",
        "question",
        _field("question", "Question", "Symbol"),
        _field("answer", "Answer", "Text"),
    ),
    _type(
        "page",
        "Page",
        "title",
        _field("title", "Title", "Symbol"),
        _field("body", "Body", "RichText"),
        _field("author", "Author", "Link"),
    ),
    _type("author", "Author", "name", _field("name", "Name", "Symbol")),
]


def _link(kind: str, key: str) -> dict[str, Any]:
    return {"sys": {"type": "Link", "linkType": kind, "id": key}}


def _rich(text: str) -> dict[str, Any]:
    leaf = {"nodeType": "text", "value": text, "marks": [], "data": {}}
    paragraph = {"nodeType": "paragraph", "content": [leaf], "data": {}}
    return {"nodeType": "document", "content": [paragraph], "data": {}}


class ApiKey(SignInServer):
    """A Delivery API key: no browser, no refresh, nothing to give back."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        self.generation += 1
        self.access = f"access-{self.tag}-{self.generation}-end"


class Contentful(Service):
    key = "contentful"
    docs = (
        f"{_CDA}/",
        f"{_CDA}/synchronization/",
        f"{_CDA}/links/",
        f"{_CDA}/assets/",
        f"{_CDA}/locales/",
        f"{_API}/errors/",
        "https://contentful.com/developers/docs/platform/technical-limits.md",
    )
    settings = {"content_type_ids": ["faq", "page"], "include_assets": True}
    api_hosts = frozenset({"cdn.contentful.com"})
    file_hosts = frozenset({FILES})
    pages = 6
    main_route = "entries"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "delete": Arrives.next,
    }
    unsupported = {
        "move": "an entry has no parent; it cannot move",
        "access_lost": "the Delivery API does not say which people may read an entry",
        "refresh": "a Delivery API key does not expire and has no refresh",
    }

    def __init__(self, name: str) -> None:
        self.space = f"space{name}"
        self.sign_in = SignIn(
            docs=(f"{_CDA}/",), authorize_url="", token_url="", scopes=(), refresh_extra=None
        )
        super().__init__(name)
        self.auth: ApiKey = ApiKey(name, self.sign_in)
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {
            "space_id": self.space,
            "environment_id": "master",
            "region": "us",
            "access_token": wrong or self.auth.access,
        }

    def unauthorized(self) -> Answer:
        return self._error(401, "AccessTokenInvalid")

    def rate_limited(self, seconds: int) -> Answer:
        answer = self._error(429, "RateLimitExceeded")
        answer.headers["X-Contentful-RateLimit-Reset"] = str(seconds)
        return answer

    @staticmethod
    def _error(status: int, code: str) -> Answer:
        body = {"sys": {"type": "Error", "id": code}, "message": "simulated"}
        return Answer(status, json=body)

    # -- the space -----------------------------------------------------------------------

    def seed(self) -> None:
        self.entries: dict[str, dict[str, Any]] = {}
        self.assets: dict[str, dict[str, Any]] = {}
        self.files: dict[str, bytes] = {}
        self.broken: set[str] = set()
        self.removed: list[tuple[str, str]] = []
        self.positions: dict[str, int] = {}
        self.queries: dict[str, tuple[str, dict[str, str]]] = {}
        self.number = 0
        self._entry("author1", "author", {"name": self.own("Ada")})
        self.first = self._faq(self.own("Holidays"), self.own("30 days"))
        self.second = self._faq(self.own("Sick leave"), self.own("Call before nine"))
        self._faq(self.own("Travel"), self.own("Economy"))
        for key, title, text in (
            ("page1", "Handbook", "Welcome aboard"),
            ("page2", "Offices", "Two floors"),
        ):
            fields = {
                "title": self.own(title),
                "body": _rich(self.own(text)),
                "author": _link("Entry", "author1"),
            }
            self._entry(key, "page", fields)
            self._expect(key, self.own(title), self.own(text), self.own("Ada"))
        self._asset("plan", "plan.txt", self.own("The plan").encode())
        self._asset("photo", "photo.png", b"an image", expected=False)
        self._asset("rules", "rules.txt", self.own("The rules").encode())

    def _stamp(self) -> str:
        return millis(self.tick() if self.number > 9 else self.early())

    def _entry(self, key: str, kind: str, fields: dict[str, Any]) -> None:
        self.number += 1
        moment = self._stamp()
        old = self.entries.get(key)
        self.entries[key] = {
            "sys": {
                "type": "Entry",
                "id": key,
                "contentType": _link("ContentType", kind),
                "createdAt": old["sys"]["createdAt"] if old else moment,
                "updatedAt": moment,
            },
            "fields": fields,
        }

    def _expect(self, key: str, title: str, *text: str) -> None:
        self.expected[f"entry:{key}"] = Expect(title, UNKNOWN, text=(title, *text))

    def _faq(self, title: str, text: str, key: str = "") -> str:
        key = key or f"faq{self.number + 1}"
        self._entry(key, "faq", {"question": title, "answer": text})
        self._expect(key, title, text)
        return key

    def _asset(
        self,
        key: str,
        name: str,
        content: bytes,
        *,
        expected: bool = True,
        host: str = FILES,
        title: str | None = None,
        size: int | None = None,
    ) -> None:
        self.number += 1
        moment = self._stamp()
        path = f"/{self.space}/{key}/t.{self.name}./{name}"
        self.files[path] = content
        fields: dict[str, Any] = {
            "file": {
                "fileName": name,
                "contentType": "text/plain",
                "url": f"//{host}{path}",
                "details": {"size": len(content) if size is None else size},
            }
        }
        if title != "":
            fields["title"] = title or f"{name} {self.name}"
        self.assets[key] = {
            "sys": {"type": "Asset", "id": key, "createdAt": moment, "updatedAt": moment},
            "fields": fields,
        }
        if expected:
            shown = fields.get("title") or name
            self.expected[f"asset:{key}"] = Expect(shown, UNKNOWN, content=content)

    def add_item(self, title: str, text: str) -> str:
        return f"entry:{self._faq(title, text)}"

    def edit(self) -> None:
        self._faq(self.own("Holidays"), self.own("28 days from now on"), self.first)

    def rename(self) -> None:
        self._faq(self.own("Vacation"), self.own("30 days"), self.first)

    def delete(self) -> None:
        del self.entries[self.second]
        del self.expected[f"entry:{self.second}"]
        self.removed.append(("DeletedEntry", self.second))

    def add_sparse(self) -> None:
        self._entry("bare", "page", {})
        self._expect("bare", "Page bare")
        self._asset("untitled", "untitled.txt", b"no title", title="")

    def add_odd(self) -> None:
        self._asset("huge", "huge.txt", b"small in truth", expected=False, size=10**12)
        self._asset(
            "closed", "closed.txt", b"embargoed", expected=False, host="assets.secure.ctfassets.net"
        )
        self._asset("broken", "broken.txt", b"cannot be read", expected=False)
        self.broken.add(f"/{self.space}/broken/t.{self.name}./broken.txt")
        self.expected["asset:broken"] = Expect(f"broken.txt {self.name}", UNKNOWN)
        fields = {"title": self.own("Odd"), "body": {"nodeType": "document"}, "author": 7}
        self._entry("odd", "page", {**fields, "extra": _link("Entry", "nobody")})
        self._expect("odd", self.own("Odd"))

    # -- API -----------------------------------------------------------------------------

    def _here(self, space: str, environment: str) -> None:
        check((space, environment) == (self.space, "master"), "another space or environment")

    @route("GET", f"{_ENV}/locales")
    def _locales(self, call: Call, space: str, environment: str) -> Answer:
        self._here(space, environment)
        return Answer(200, json={"total": 2, "items": _LOCALES})

    @route("GET", f"{_ENV}/content_types", optional=("limit", "skip", "order"))
    def _content_types(self, call: Call, space: str, environment: str) -> Answer:
        self._here(space, environment)
        skip = int(call.query.get("skip", "0"))
        limit = int(call.query.get("limit", "100"))
        check(0 < limit <= 1000, "limit is at most 1000")
        rows = _TYPES[skip : skip + limit]
        return Answer(200, json={"total": len(_TYPES), "items": rows})

    _QUERY = ("cursor", "pageNext", "limit", "order", "content_type", "locale", "sys.id[in]")
    _ENTRIES = (*_QUERY, "include")

    @route("GET", f"{_ENV}/entries", optional=_ENTRIES)
    def _entries(self, call: Call, space: str, environment: str) -> Answer:
        self._here(space, environment)
        # Without it every answer would also carry the linked entries.
        check("pageNext" in call.query or call.query.get("include") == "0", "links come along")
        return self._collection("entries", self.entries, call)

    @route("GET", f"{_ENV}/assets", optional=_QUERY)
    def _asset_list(self, call: Call, space: str, environment: str) -> Answer:
        self._here(space, environment)
        check("content_type" not in call.query, "assets have no content type")
        return self._collection("assets", self.assets, call)

    def _collection(self, path: str, rows: dict[str, Any], call: Call) -> Answer:
        query = call.query
        limit = int(query.get("limit", "100"))
        check(0 < limit <= 1000, "limit is between 1 and 1000")
        check(query.get("locale", "*") in ("*", "en-US", "de-DE"), "an unknown locale")
        if query.get("cursor") == "true" or "pageNext" in query:
            return self._page(path, rows, query, limit)
        if wanted := query.get("sys.id[in]"):
            found = [rows[key] for key in wanted.split(",") if key in rows]
        else:
            check(query.get("order") == "-sys.updatedAt", "an unexpected order")
            found = sorted(rows.values(), key=lambda row: row["sys"]["updatedAt"], reverse=True)
        body = {"total": len(found), "skip": 0, "limit": limit, "items": found[:limit]}
        return Answer(200, json=body)

    def _page(self, path: str, rows: dict[str, Any], query: dict[str, str], limit: int) -> Answer:
        token = query.get("pageNext")
        if token:
            locked = set(query) - {"pageNext", "limit"}
            check(not locked, f"{locked} cannot change between pages")
            check(token in self.queries, "a cursor nobody handed out")
            listing, first = self.queries[token]
        else:
            check(query.get("order") == "sys.createdAt", "an unexpected order")
            listing, first = f"{path}:{query.get('content_type', '')}", dict(query)
        found = sorted(rows.values(), key=lambda row: row["sys"]["createdAt"])
        if kind := first.get("content_type"):
            found = [row for row in found if row["sys"]["contentType"]["sys"]["id"] == kind]
        shown, following = self.paging.cut(
            listing, found, limit=limit, token=token, main=path == "entries"
        )
        pages = {}
        if following:
            self.queries[following] = (listing, first)
            pages["next"] = f"/spaces/{self.space}/environments/master/{path}?pageNext={following}"
        return Answer(200, json={"limit": limit, "items": shown, "pages": pages})

    @route("GET", f"{_ENV}/sync", optional=("initial", "type", "sync_token"))
    def _sync(self, call: Call, space: str, environment: str) -> Answer:
        self._here(space, environment)
        query = call.query
        if query.get("initial") == "true":
            check(query.get("type") == "Deletion", "only removals are subscribed")
            start = len(self.removed)
        else:
            check(set(query) == {"sync_token"}, "later calls take only the token")
            check(query["sync_token"] in self.positions, "a sync token nobody handed out")
            start = self.positions[query["sync_token"]]
        token = f"sync.{self.name}.{len(self.positions) + 1}"
        self.positions[token] = len(self.removed)
        items = [{"sys": {"type": kind, "id": key}} for kind, key in self.removed[start:]]
        address = f"https://cdn.contentful.com/spaces/{space}/environments/{environment}/sync"
        body = {"sys": {"type": "Array"}, "items": items}
        return Answer(200, json={**body, "nextSyncUrl": f"{address}?sync_token={token}"})

    @route("GET", "/{path:path}", host=FILES)
    def _file(self, call: Call, path: str) -> Answer:
        path = f"/{path}"
        check("authorization" not in call.headers, "a file host gets no key")
        if path in self.broken or path not in self.files:
            return Answer(403)
        return Answer(200, content=self.files[path])


SIMULATION = Contentful
