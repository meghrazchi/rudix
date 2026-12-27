"""A company at Help Scout: two Docs sites (one behind a sign-in) and two shared inboxes.

Written from the Docs API and Inbox API documentation. One sign-in holds the Docs API key
(HTTP Basic) and an app's ID and secret (client credentials) for the Inbox API.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DEV = "https://developer.helpscout.com"
_DOCS = f"{_DEV}/docs-api"
_BOX = f"{_DEV}/mailbox-api"
_DOCS_HOST = "docsapi.helpscout.net"
_BOX_HOST = "api.helpscout.net"
_PEOPLE = {1: ("vera", "owner"), 2: ("olga", "user"), 3: ("gino", "light user")}
_APP = "https://secure.helpscout.net"


class Keys(SignInServer):
    """A Docs API key, an app secret, and the access tokens the app gets."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        """New keys, as typed in when connecting again."""
        self.generation += 1
        self.active = True
        self.issued = 0
        self.access = ""

    @property
    def docs_key(self) -> str:
        return f"simulated-docs-{self.tag}-{self.generation}-end"

    @property
    def app_secret(self) -> str:
        return f"simulated-secret-{self.tag}-{self.generation}-end"

    def token_answer(self) -> Answer:
        self.issued += 1
        self.access = f"simulated-token-{self.tag}-{self.generation}-{self.issued}-end"
        body = {"access_token": self.access, "token_type": "bearer", "expires_in": 172800}
        return Answer(200, json=body)

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        found = []
        for number in range(1, self.generation + 1):
            found += [f"simulated-{kind}-{self.tag}-{number}-end" for kind in ("docs", "secret")]
            found += [f"simulated-token-{self.tag}-{number}-{n}-end" for n in range(1, 4)]
        return found


class HelpScout(Service):
    key = "help_scout"
    docs = (
        f"{_DOCS}/",
        f"{_DOCS}/collections/list/",
        f"{_DOCS}/collections/get/",
        f"{_DOCS}/categories/list/",
        f"{_DOCS}/categories/get/",
        f"{_DOCS}/articles/list/",
        f"{_DOCS}/articles/get/",
        f"{_DOCS}/sites/get/",
        f"{_DOCS}/sites/restrictions/get/",
        f"{_BOX}/overview/authentication/",
        f"{_BOX}/overview/rate-limiting/",
        f"{_BOX}/endpoints/users/list/",
        f"{_BOX}/endpoints/users/me/",
        f"{_BOX}/endpoints/inboxes/list/",
        f"{_BOX}/endpoints/inboxes/get/",
        f"{_BOX}/endpoints/conversations/list-v3/",
        f"{_BOX}/endpoints/conversations/get-v3/",
        f"{_BOX}/endpoints/conversations/threads/list-v3/",
    )
    api_hosts = frozenset({_DOCS_HOST, _BOX_HOST})
    settings = {"sources": ["docs", "inbox:11", "inbox:12"]}
    pages = 7
    main_route = "articles"
    narrows = True
    arrives = dict.fromkeys(
        ("edit", "new", "rename", "move", "delete", "access_lost"), Arrives.next
    )
    unsupported = {"refresh": "client credentials have no refresh token; a new one is asked for"}

    def __init__(self, name: str) -> None:
        self.sign_in = SignIn(
            docs=(f"{_BOX}/overview/authentication/",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: Keys = Keys(name, self.sign_in)
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]
        self.shown_empty = False

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {
            "docs_api_key": wrong or self.auth.docs_key,
            "app_id": f"app-{self.name}-id",
            "app_secret": wrong or self.auth.app_secret,
        }

    # -- sign-in -----------------------------------------------------------------------

    def is_signed_in(self, call: Call) -> bool:
        if call.path == "/v2/oauth2/token":
            return True  # the route checks the fields
        header = call.headers.get("authorization", "")
        if call.host == _DOCS_HOST:
            pair = base64.b64encode(f"{self.auth.docs_key}:X".encode()).decode()
            return self.auth.active and header == f"Basic {pair}"
        return self.auth.active and header == f"Bearer {self.auth.access}"

    def knows(self, call: Call) -> bool:
        if call.host == _DOCS_HOST:
            pair = call.headers.get("authorization", "").removeprefix("Basic ")
            return f"-{self.name}-" in base64.b64decode(pair).decode()
        return f"-{self.name}-" in call.everything()

    def unauthorized(self) -> Answer:
        return Answer(401, json={"error": "simulated: invalid key or token"})

    def rate_limited(self, seconds: int) -> Answer:
        headers = {"retry-after": str(seconds), "x-ratelimit-retry-after": str(seconds)}
        return Answer(429, headers=headers, json={"error": "simulated: throttled"})

    @route("POST", "/v2/oauth2/token", host=_BOX_HOST)
    def _token(self, call: Call) -> Answer:
        fields = dict(call.form)
        check(fields.pop("grant_type", "") == "client_credentials", "grant_type")
        check(set(fields) == {"client_id", "client_secret"}, "the app's ID and secret")
        if not self.auth.active or fields["client_secret"] != self.auth.app_secret:
            return Answer(401, json={"error": "invalid_client"})
        return self.auth.token_answer()

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.live = False
        self.number = 100
        self.users = dict(_PEOPLE)
        self.inboxes: dict[int, dict[str, Any]] = {
            11: {"name": "Support", "members": [1, 2]},
            12: {"name": "Sales", "members": [3]},
            13: {"name": "Not chosen", "members": [1]},
        }
        self.sites = {
            "s1": {"status": "active", "hasPublicSite": True, "restricted": False},
            "s2": {"status": "active", "hasPublicSite": True, "restricted": True},
        }
        self.collections = {
            "c1": {"site": "s1", "visibility": "public"},
            "c2": {"site": "s1", "visibility": "private"},
            "c3": {"site": "s2", "visibility": "public"},
        }
        self.categories = {
            "k1": {"collection": "c1", "visibility": "public"},
            "k2": {"collection": "c1", "visibility": "private"},
        }
        self.articles: dict[str, dict[str, Any]] = {}
        self.conversations: dict[int, dict[str, Any]] = {}
        self.broken: set[str] = set()
        # Collections and inboxes that Help Scout does not give to this key and app any more.
        self.refused: set[str | int] = set()
        self.first = self._article("c1", self.own("Opening hours"), self.own("Nine to five"))
        self.second = self._article("c1", self.own("Shipping"), self.own("Three days"))
        self.limited = self._article(
            "c1", self.own("Partner prices"), self.own("Ask Olga"), category="k2"
        )
        self.inside = self._article("c2", self.own("Refund rules"), self.own("Ask the boss"))
        self._article("c3", self.own("For customers"), self.own("Signed in only"))
        self._article("c1", "Unfinished", "nobody reads this", status="notpublished")
        self.talk = self._conversation(self.own("Broken cup"), self.own("It leaks"), 11)
        self._conversation(self.own("Late parcel"), self.own("Where is it"), 11)
        self.sale = self._conversation(self.own("Big order"), self.own("A thousand"), 12)
        # None of these may be synced.
        self._conversation("Junk", "buy now", 11, status="spam")
        self._conversation("Half written", "not sent", 11, state="draft")
        self._conversation("Elsewhere", "not chosen", 13)
        self.live = True

    def _now(self) -> str:
        return iso(self.tick() if self.live else self.early())

    def _next(self) -> int:
        self.number += 1
        return self.number

    @property
    def _team(self) -> frozenset[str]:
        return frozenset(self.person(name) for name, _ in self.users.values())

    def _members(self, inbox: int) -> frozenset[str]:
        return frozenset(self.person(self.users[u][0]) for u in self.inboxes[inbox]["members"])

    def _article(
        self,
        collection: str,
        title: str,
        text: str,
        *,
        category: str | None = None,
        status: str = "published",
    ) -> str:
        number = f"a{self._next()}"
        when = self._now()
        if category is None and collection == "c1":
            category = "k1"
        self.articles[number] = {
            "collection": collection,
            "categories": [category] if category else [],
            "name": title,
            "text": f"<p>{text}</p>",
            "status": status,
            "updatedAt": when,
            "lastPublishedAt": when,
        }
        item_id = f"article:{number}"
        if status == "published":
            public = collection == "c1" and category != "k2"
            self.expected[item_id] = Expect(title, PUBLIC if public else self._team, (text,))
        return item_id

    def _conversation(
        self,
        subject: str,
        text: str,
        inbox: int,
        *,
        status: str = "active",
        state: str = "published",
    ) -> str:
        number = self._next()
        self.conversations[number] = {
            "subject": subject,
            "mailboxId": inbox,
            "status": status,
            "state": state,
            "createdAt": self._now(),
            "userUpdatedAt": None,
            "threads": [],
        }
        self._thread(number, "customer", text)
        item_id = f"conversation:{number}"
        if status == "active" and state == "published" and inbox != 13:
            self.expected[item_id] = Expect(subject, self._members(inbox), (text, "Customer"))
        return item_id

    def _thread(self, number: int, kind: str, text: str, *, state: str = "published") -> None:
        talk = self.conversations[number]
        when = self._now()
        by = "customer" if kind == "customer" else "user"
        talk["threads"].append(
            {
                "id": self._next(),
                "type": kind,
                "state": state,
                "status": "active",
                "body": f"<div>{text}</div>",
                "createdBy": {"id": 1, "type": by},
                "createdAt": when,
            }
        )
        talk["waiting"] = when

    def _art(self, item_id: str) -> dict[str, Any]:
        return self.articles[item_id.partition(":")[2]]

    def _talk(self, item_id: str) -> dict[str, Any]:
        return self.conversations[int(item_id.partition(":")[2])]

    def _expect(self, item_id: str, **changes: Any) -> None:
        want = self.expected[item_id]
        values = {"title": want.title, "readers": want.readers, "text": want.text, **changes}
        self.expected[item_id] = Expect(**values)

    def _publish(self, item_id: str, **changes: Any) -> None:
        when = self._now()
        self._art(item_id).update(changes, updatedAt=when, lastPublishedAt=when)

    def add_item(self, title: str, text: str) -> str:
        return self._article("c1", title, text)

    def new(self) -> None:
        super().new()
        self._conversation(self.own("New question"), self.own("just asked"), 12)

    def edit(self) -> None:
        text, reply = self.own("Ten to four"), self.own("A new cup is sent")
        self._publish(self.first, text=f"<p>{text}</p>")
        self._expect(self.first, text=(text,))
        number = int(self.talk.partition(":")[2])
        self._thread(number, "message", reply)
        self._thread(number, "message", "an unsent draft", state="draft")
        self.conversations[number]["userUpdatedAt"] = self._now()
        self._expect(self.talk, text=(*self.expected[self.talk].text, reply))

    def rename(self) -> None:
        name = self.own("Another name")
        self._publish(self.first, name=name)
        self._talk(self.talk).update(subject=name, userUpdatedAt=self._now())
        for item_id in (self.first, self.talk):
            self._expect(item_id, title=name)

    def move(self) -> None:
        """An article goes into a private category, a conversation to the other inbox."""
        self._publish(self.second, categories=["k2"])
        self._expect(self.second, readers=self._team)
        self._talk(self.talk).update(mailboxId=12, userUpdatedAt=self._now())
        self._expect(self.talk, readers=self._members(12))

    def delete(self) -> None:
        """An article is unpublished, one deleted; a conversation is deleted, one is spam."""
        self._art(self.first).update(status="notpublished", updatedAt=self._now())
        del self.articles[self.inside.partition(":")[2]]
        self._talk(self.talk).update(state="deleted")
        self._talk(self.sale).update(status="spam")
        for item_id in (self.first, self.inside, self.talk, self.sale):
            del self.expected[item_id]

    def access_lost(self) -> None:
        before = self._members(11)
        self.inboxes[11]["members"].remove(2)
        for item_id, want in self.expected.items():
            if want.readers == before:
                self._expect(item_id, readers=self._members(11))

    def refuse(self, *containers: str | int) -> list[str]:
        """The key loses collections, the app loses inboxes; what Rudix must drop."""
        self.refused |= set(containers)
        lost = [f"article:{n}" for n, a in self.articles.items() if a["collection"] in containers]
        lost += [
            f"conversation:{n}"
            for n, talk in self.conversations.items()
            if talk["mailboxId"] in containers
        ]
        for item_id in lost:
            self.expected.pop(item_id, None)
        return lost

    def _forbidden(self) -> Answer:
        return Answer(403, json={"error": "Access denied"})

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Only for the team")
        self._publish(self.first, text=f"<p>{secret}</p>", categories=["k2"])
        self._expect(self.first, readers=self._team, text=(secret,))
        return secret

    def add_sparse(self) -> None:
        item = self._article("c1", "", self.own("no title"))
        self._art(item).update(updatedAt=None, categories=[])
        self._expect(item, title="Article")
        item = self._conversation("", self.own("bare"), 11)
        self._talk(item)["waiting"] = None
        self._expect(item, title="Conversation")

    def add_odd(self) -> None:
        odd = self._article("c1", self.own("Odd"), self.own("readable"))
        html = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;<![x"
        self._art(odd)["text"] = html
        broken = self._article("c1", self.own("Broken"), "cannot be read")
        self.broken.add(broken.partition(":")[2])
        # It is listed, so it is known; its text never arrives.
        self._expect(broken, text=())

    # -- the Docs API --------------------------------------------------------------------

    def _page(
        self, listing: str, name: str, rows: list[Any], call: Call, *, main: bool = False
    ) -> Answer:
        """``page`` and ``pages``, as every Docs list answers."""
        size = min(int(call.query.get("pageSize", "50")), self.paging.cap)
        check(1 <= size <= 100, "pageSize is at most 100")
        number = int(call.query.get("page", "1"))
        pages = max(1, -(-len(rows) // size))
        check(bool(self.paging.quirk) or number <= pages, "a page nobody announced")
        start = (number - 1) * size
        shown = rows[start : start + size]
        quirk = self.paging.quirk if main else ""
        if quirk == "endless":
            self.paging.quirk_used = True
            shown, pages = rows[:size], number + 1
        elif quirk == "empty_page":
            # One page comes back empty and everything behind it moves one page on.
            self.paging.quirk_used = True
            if number == 1:
                shown = []
            else:
                shown = rows[start - size : start]
            pages += 1
        elif quirk == "repeated_item" and pages > 1:
            self.paging.quirk_used = True
            if number > 1:
                shown = rows[start - 1 : start - 1 + size]
            pages = max(1, -(-(len(rows) + 1) // size))
        body = {"page": number, "pages": pages, "count": len(rows), "items": shown}
        return Answer(200, json={name: body} if name else body)

    def _collection_row(self, number: str) -> dict[str, Any]:
        row = self.collections[number]
        return {
            "id": number,
            "siteId": row["site"],
            "visibility": row["visibility"],
            "name": f"Collection {number}",
            "createdBy": 1,
            "updatedBy": 1,
        }

    @route("GET", "/v1/collections", optional=("page",), host=_DOCS_HOST)
    def _collections(self, call: Call) -> Answer:
        rows = [self._collection_row(key) for key in self.collections]
        return self._page("collections", "collections", rows, call)

    @route("GET", "/v1/collections/{number}", host=_DOCS_HOST)
    def _collection(self, call: Call, number: str) -> Answer:
        return Answer(200, json={"collection": self._collection_row(number)})

    @route("GET", "/v1/sites/{number}", host=_DOCS_HOST)
    def _site(self, call: Call, number: str) -> Answer:
        site = self.sites[number]
        row = {"id": number, "status": site["status"], "hasPublicSite": site["hasPublicSite"]}
        return Answer(200, json={"site": {**row, "createdBy": 1, "mailboxId": 11}})

    @route("GET", "/v1/sites/{number}/restricted", host=_DOCS_HOST)
    def _restricted(self, call: Call, number: str) -> Answer:
        if not self.sites[number]["restricted"]:
            return Answer(200, json={"enabled": False})
        return Answer(200, json={"enabled": True, "authentication": "CALLBACK"})

    @route("GET", "/v1/collections/{number}/categories", optional=("page",), host=_DOCS_HOST)
    def _categories(self, call: Call, number: str) -> Answer:
        rows = [
            {"id": key, "collectionId": number}
            for key, row in self.categories.items()
            if row["collection"] == number
        ]
        return self._page(f"categories {number}", "categories", rows, call)

    @route("GET", "/v1/categories/{number}", host=_DOCS_HOST)
    def _category(self, call: Call, number: str) -> Answer:
        row = self.categories[number]
        body = {"id": number, "collectionId": row["collection"], "visibility": row["visibility"]}
        return Answer(200, json={"category": body})

    def _article_ref(self, number: str) -> dict[str, Any]:
        article = self.articles[number]
        return {
            "id": number,
            "collectionId": article["collection"],
            "status": article["status"],
            "name": article["name"],
            "publicUrl": f"https://{self.name}.helpscoutdocs.com/article/{number}",
            "updatedAt": article["updatedAt"],
            "lastPublishedAt": article["lastPublishedAt"],
        }

    def _article_refs(self, call: Call, wanted: Any) -> list[dict[str, Any]]:
        status = call.query.get("status", "all")
        check(status in ("all", "published", "notpublished"), "an unknown status")
        check(call.query.get("order", "desc") in ("asc", "desc"), "order")
        return [
            self._article_ref(key)
            for key, article in self.articles.items()
            if wanted(article) and status in ("all", article["status"])
        ]

    _LISTED = ("page", "pageSize", "status", "sort", "order")

    @route("GET", "/v1/collections/{number}/articles", optional=_LISTED, host=_DOCS_HOST)
    def _articles(self, call: Call, number: str) -> Answer:
        if number in self.refused:
            return self._forbidden()
        rows = self._article_refs(call, lambda article: article["collection"] == number)
        return self._page(number, "articles", rows, call, main=number == "c1")

    @route("GET", "/v1/categories/{number}/articles", optional=_LISTED, host=_DOCS_HOST)
    def _category_articles(self, call: Call, number: str) -> Answer:
        rows = self._article_refs(call, lambda article: number in article["categories"])
        return self._page(f"category {number}", "articles", rows, call)

    @route("GET", "/v1/articles/{number}", host=_DOCS_HOST)
    def _one_article(self, call: Call, number: str) -> Answer:
        if number in self.broken:
            return Answer(403, json={"error": "Access denied"})
        if number not in self.articles:
            return Answer(404, json={"code": 404, "error": "Resource not found"})
        article = self.articles[number]
        if article["collection"] in self.refused:
            return self._forbidden()
        body = {**self._article_ref(number), "text": article["text"]}
        return Answer(200, json={"article": {**body, "categories": article["categories"]}})

    # -- the Inbox API -----------------------------------------------------------------

    @staticmethod
    def _numbered(name: str, rows: list[Any], call: Call) -> Answer:
        size = 50
        number = int(call.query.get("page", "1"))
        total = max(1, -(-len(rows) // size))
        body = {
            "_embedded": {name: rows[(number - 1) * size : number * size]},
            "page": {"number": number, "size": size, "totalPages": total},
        }
        return Answer(200, json=body)

    @route("GET", "/v2/users/me", host=_BOX_HOST)
    def _me(self, call: Call) -> Answer:
        company = sum(self.name.encode())
        return Answer(200, json={"id": 1, "companyId": company})

    @route("GET", "/v2/users", optional=("page", "mailbox"), host=_BOX_HOST)
    def _users(self, call: Call) -> Answer:
        chosen = call.query.get("mailbox")
        members = self.inboxes[int(chosen)]["members"] if chosen else list(self.users)
        rows = [
            {
                "id": number,
                "email": self.person(self.users[number][0]),
                "role": self.users[number][1],
                "type": "user",
                "lastVisit": "2024-01-01T00:00:00Z",
            }
            for number in members
        ]
        # Somebody invited who has not accepted, and a team.
        rows.append({"id": 8, "email": self.person("pia"), "role": "user", "type": "user"})
        rows[-1]["lastVisit"] = None
        rows.append({"id": 9, "role": "user", "type": "team", "lastVisit": None})
        return self._numbered("users", rows, call)

    def _inbox_row(self, number: int) -> dict[str, Any]:
        return {"id": number, "name": self.inboxes[number]["name"]}

    @route("GET", "/v2/mailboxes", optional=("page",), host=_BOX_HOST)
    def _mailboxes(self, call: Call) -> Answer:
        return self._numbered("mailboxes", [self._inbox_row(n) for n in self.inboxes], call)

    @route("GET", "/v2/mailboxes/{number}", host=_BOX_HOST)
    def _mailbox(self, call: Call, number: str) -> Answer:
        if int(number) not in self.inboxes:
            return Answer(404)
        if int(number) in self.refused:
            return self._forbidden()
        return Answer(200, json=self._inbox_row(int(number)))

    def _conversation_row(self, number: int) -> dict[str, Any]:
        talk = self.conversations[number]
        sent = [t for t in talk["threads"] if t["state"] == "published"]
        row = {
            "id": number,
            "number": number,
            "subject": talk["subject"],
            "mailboxId": talk["mailboxId"],
            "status": talk["status"],
            "state": talk["state"],
            "threads": len(sent),
            "preview": sent[-1]["body"][:80] if sent else "",
            "createdAt": talk["createdAt"],
            "_links": {"web": {"href": f"{_APP}/conversation/{number}/{number}"}},
        }
        if talk["userUpdatedAt"]:
            row["userUpdatedAt"] = talk["userUpdatedAt"]
        if talk.get("waiting"):
            row["customerWaitingSince"] = {"time": talk["waiting"]}
        return row

    _FILTERS = ("inboxId", "status", "modifiedSince", "sortField", "sortOrder", "cursor")

    @route("GET", "/v3/conversations", optional=_FILTERS, host=_BOX_HOST)
    def _talks(self, call: Call) -> Answer:
        inbox = int(call.query["inboxId"])
        if inbox in self.refused:
            return self._forbidden()
        asked = set(call.query.get("status", "active").split(","))
        check(asked <= {"active", "all", "closed", "open", "pending", "spam"}, "status")
        check(call.query.get("sortField", "createdAt") == "createdAt", "sortField")
        datetime.fromisoformat(call.query["modifiedSince"])
        rows = [
            self._conversation_row(number)
            for number, talk in self.conversations.items()
            if talk["mailboxId"] == inbox and talk["status"] in asked
        ]
        shown, following = self.paging.cut(
            f"inbox {inbox}", rows, limit=25, token=call.query.get("cursor")
        )
        links: dict[str, Any] = {"self": {"href": "https://api.helpscout.net/v3/conversations"}}
        if following:
            query = urlencode({**call.query, "cursor": following})
            links["next"] = {"href": f"https://api.helpscout.net/v3/conversations?{query}"}
        return Answer(200, json={"_embedded": {"conversations": shown}, "_links": links})

    @route("GET", "/v3/conversations/{number}", host=_BOX_HOST)
    def _talk_by_id(self, call: Call, number: str) -> Answer:
        if int(number) not in self.conversations:
            return Answer(404)
        if self.conversations[int(number)]["mailboxId"] in self.refused:
            return self._forbidden()
        return Answer(200, json=self._conversation_row(int(number)))

    @route("GET", "/v3/conversations/{number}/threads", optional=("page",), host=_BOX_HOST)
    def _threads(self, call: Call, number: str) -> Answer:
        talk = self.conversations[int(number)]
        check(talk["mailboxId"] != 13, "a conversation of an inbox that is not chosen was read")
        return self._numbered("threads", talk["threads"][::-1], call)


SIMULATION = HelpScout
