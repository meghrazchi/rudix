"""An Intercom workspace in Europe, with a help center, internal articles, and an inbox."""
# ruff: noqa: RUF012

from __future__ import annotations

import math
from datetime import datetime
from time import time
from typing import Any
from uuid import uuid4

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import PUBLIC, UNKNOWN, Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_REFERENCE = "https://developers.intercom.com/docs/references/rest-api/api.intercom.io"
_LEARN = "https://developers.intercom.com/docs/build-an-integration/learn-more"
_PAGE = ("page", "per_page")
_PEOPLE = {1: "vera", 2: "olga", 3: "gino"}
_NUMBERS = "Intercom counts pages and says how many there are"


def _error(status: int, code: str, **headers: str) -> Answer:
    errors = [{"code": code, "message": "simulated"}]
    body = {"type": "error.list", "request_id": str(uuid4()), "errors": errors}
    return Answer(status, json=body, headers=headers)


class Intercom(Service):
    key = "intercom"
    docs = (
        f"{_REFERENCE}/articles/listarticles",
        f"{_REFERENCE}/internal-articles/listinternalarticles",
        f"{_REFERENCE}/content/searchcontent",
        f"{_REFERENCE}/help-center/listhelpcenters",
        f"{_REFERENCE}/conversations/searchconversations",
        f"{_REFERENCE}/conversations/retrieveconversation",
        f"{_REFERENCE}/admins/listadmins",
        f"{_REFERENCE}/admins/identifyadmin",
        f"{_LEARN}/rest-apis/pagination",
        "https://developers.intercom.com/docs/references/rest-api/errors/rate-limiting",
        "https://github.com/intercom/Intercom-OpenAPI",
    )
    sign_in = SignIn(
        docs=(
            f"{_LEARN}/authentication/setting-up-oauth",
            f"{_LEARN}/authentication/installing-uninstalling-apps",
        ),
        authorize_url="https://app.eu.intercom.com/oauth",
        token_url="https://api.intercom.io/auth/eagle/token",
        scopes=(),
        refresh_extra=None,
        expires_in=None,
        revoke=Revoke(
            "POST", "https://api.intercom.io/auth/uninstall", "bearer", gives_back=("access",)
        ),
    )
    api_hosts = frozenset({"api.eu.intercom.io"})
    connect = {"workspace_address": "app.eu.intercom.com"}
    settings = {"include_conversations": True}
    # Two pages of articles, the published ids, one of internal articles, one of conversations,
    # and the end.
    pages = 6
    main_route = "articles"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "refresh": "Intercom's tokens do not expire and there is no refresh token",
        "empty_page": _NUMBERS,
    }

    def seed(self) -> None:
        self.articles: list[dict[str, Any]] = []
        self.internal: list[dict[str, Any]] = []
        self.unpublished: set[int] = set()
        self.conversations: list[dict[str, Any]] = []
        self.deleted: list[dict[str, Any]] = []
        self.broken: set[int] = set()
        self.teammates = dict(_PEOPLE)
        self.live = False
        self.first = self._article(self.own("Opening hours"), self.own("Nine to five"))
        self.limited = self._article(
            self.own("Prices for partners"), self.own("Ask Olga"), audience="restricted"
        )
        self._article(self.own("Shipping"), self.own("Three days"))
        self._article("Draft", "not published", state="draft")
        self.inside = self._internal(self.own("Refund rules"), self.own("Ask the boss"))
        self._internal("Unfinished", "nobody has read this", published=False)
        self.talk = self._conversation(self.own("Broken cup"), self.own("It leaks"), 2)
        self.other_talk = self._conversation(self.own("Late parcel"), self.own("Where?"), 0)
        self._conversation("Still open", "no answer yet", 2, state="open")
        self.live = True

    # -- data ------------------------------------------------------------------------

    def _now(self) -> int:
        return int((self.tick() if self.live else self.early()).timestamp())

    @property
    def _team(self) -> frozenset[str]:
        # Only the connected teammate has an address known to be verified.
        return frozenset(self._shown(number) for number in self.teammates)

    def _shown(self, number: int) -> str:
        return self.person("vera") if number == 1 else str(number)

    def _article(
        self, title: str, text: str, *, audience: str = "everyone", state: str = "published"
    ) -> str:
        number = 300 + len(self.articles) + 50 * self.live
        self.articles.append(
            {
                "type": "article",
                "id": str(number),
                "title": title,
                "description": "",
                "body": f'<h1>{title}</h1><p>{text}</p><img src="https://x.test/?signature=1">',
                "state": state,
                "help_center_audience": audience,
                "updated_at": self._now(),
                "url": f"https://help.{self.name}.example.test/en/articles/{number}-a"
                if state == "published"
                else None,
            }
        )
        item_id = f"article:{number}"
        if state == "published":
            readers = PUBLIC if audience == "everyone" else self._team
            self.expected[item_id] = Expect(title, readers, (text,))
        return item_id

    def _internal(self, title: str, text: str, *, published: bool = True) -> str:
        number = 500 + len(self.internal)
        self.internal.append(
            {
                "id": number,
                "title": title,
                "body": f"<p>{text}</p>",
                "owner_id": 1,
                "author_id": 1,
                "locale": "en",
                "updated_at": self._now(),
            }
        )
        if published:
            self.expected[f"internal:{number}"] = Expect(title, self._team, (text,))
        else:
            self.unpublished.add(number)
        return f"internal:{number}"

    def _conversation(self, title: str, text: str, assignee: int, *, state: str = "closed") -> str:
        number = 700 + len(self.conversations)
        now = self._now()
        customer = {"type": "user", "id": "c1", "name": "Carl", "email": "carl@example.test"}
        self.conversations.append(
            {
                "type": "conversation",
                "id": str(number),
                "title": title,
                "state": state,
                "created_at": now,
                "updated_at": now,
                "admin_assignee_id": assignee,
                "team_assignee_id": 9,
                "source": {"type": "conversation", "body": f"<p>{text}</p>", "author": customer},
                "parts": [self._part("note", "a secret remark", now)],
            }
        )
        if state == "closed":
            readers = frozenset({self._shown(assignee)}) if assignee else UNKNOWN
            self.expected[f"conversation:{number}"] = Expect(title, readers, (text, "Customer"))
        return f"conversation:{number}"

    @staticmethod
    def _part(kind: str, text: str, when: int) -> dict[str, Any]:
        olga = {"type": "admin", "id": "2", "name": "Olga", "email": "olga@example.test"}
        body = f"<p>{text}</p>"
        return {"part_type": kind, "body": body, "created_at": when, "author": olga}

    @staticmethod
    def _find(rows: list[dict[str, Any]], item_id: str) -> dict[str, Any]:
        return next(row for row in rows if str(row["id"]) == item_id.partition(":")[2])

    def add_item(self, title: str, text: str) -> str:
        return self._article(title, text)

    def new(self) -> None:
        super().new()
        self._internal(self.own("New rule"), self.own("be kind"))
        self._conversation(self.own("New question"), self.own("just answered"), 3)

    def edit(self) -> None:
        text = self.own("Ten to four")
        article = self._find(self.articles, self.first)
        article.update(body=f"<p>{text}</p>", updated_at=self._now())
        self.expected[self.first] = Expect(article["title"], PUBLIC, (text,))
        now = self._now()
        talk = self._find(self.conversations, self.talk)
        talk["updated_at"] = now
        talk["parts"].append(self._part("comment", self.own("New cup sent"), now))
        want = self.expected[self.talk]
        texts = (*want.text, self.own("New cup sent"), "Olga")
        self.expected[self.talk] = Expect(want.title, want.readers, texts)

    def rename(self) -> None:
        name = self.own("Another name")
        for item_id, rows in ((self.first, self.articles), (self.inside, self.internal)):
            self._find(rows, item_id).update(title=name, updated_at=self._now())
            self.expected[item_id] = Expect(name, self.expected[item_id].readers, (name,))

    def move(self) -> None:
        """A conversation goes to somebody else, one is opened again, and a limited article
        is shown to everybody."""
        self._find(self.conversations, self.talk).update(
            admin_assignee_id=3, updated_at=self._now()
        )
        want = self.expected[self.talk]
        self.expected[self.talk] = Expect(want.title, frozenset({"3"}), want.text)
        self._find(self.conversations, self.other_talk).update(state="open", updated_at=self._now())
        del self.expected[self.other_talk]
        self._find(self.articles, self.limited)["help_center_audience"] = "everyone"
        want = self.expected[self.limited]
        self.expected[self.limited] = Expect(want.title, PUBLIC, want.text)

    def delete(self) -> None:
        """An article is taken offline, an internal one and a conversation are deleted."""
        self._find(self.articles, self.first).update(state="draft", updated_at=self._now())
        self.internal.remove(self._find(self.internal, self.inside))
        talk = self._find(self.conversations, self.talk)
        self.conversations.remove(talk)
        self.deleted.insert(
            0, {"type": "conversation", "id": talk["id"], "deleted_at": self._now()}
        )
        for item_id in (self.first, self.inside, self.talk):
            del self.expected[item_id]

    def access_lost(self) -> None:
        before = self._team
        del self.teammates[3]
        for item_id, want in self.expected.items():
            if want.readers == before:
                self.expected[item_id] = Expect(want.title, self._team, want.text)

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Only for partners")
        self._find(self.articles, self.first).update(
            body=f"<p>{secret}</p>", help_center_audience="restricted", updated_at=self._now()
        )
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, self._team, (secret,))
        return secret

    def add_sparse(self) -> None:
        number = self._article("", self.own("no title")).partition(":")[2]
        article = self._find(self.articles, f"article:{number}")
        for name in ("title", "description", "url", "help_center_audience", "updated_at"):
            article[name] = None
        self.expected[f"article:{number}"] = Expect(
            f"Article {number}", UNKNOWN, (self.own("no title"),)
        )
        number = self._internal("", self.own("bare")).partition(":")[2]
        for name in ("title", "locale", "updated_at"):
            self._find(self.internal, f"internal:{number}").pop(name)
        self.expected[f"internal:{number}"] = Expect(
            f"Internal article {number}", self._team, (self.own("bare"),)
        )

    def add_odd(self) -> None:
        odd = self._article(self.own("Odd"), self.own("readable"))
        body = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self._find(self.articles, odd)["body"] = body
        broken = self._article(self.own("Broken"), "cannot be downloaded")
        self.broken.add(int(broken.partition(":")[2]))
        self.expected[broken] = Expect(self.own("Broken"), PUBLIC)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        reset = math.floor(time()) + seconds
        return _error(429, "rate_limit_exceeded", **{"X-RateLimit-Reset": str(reset)})

    def unauthorized(self) -> Answer:
        return _error(401, "unauthorized")

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.headers.get("intercom-version") == "2.19", "the version header is missing")

    def _numbered(
        self, call: Call, key: str, rows: list[Any], *, most: int, main: bool = False
    ) -> Answer:
        page, size = int(call.query.get("page", "1")), int(call.query.get("per_page", "25"))
        check(1 <= size <= most, f"per_page is 1 to {most}")
        quirk = self.paging.quirk if main else ""
        if quirk == "repeated_item" and size < len(rows):
            # Somebody edited an article in between and the pages shifted.
            self.paging.quirk_used = True
            rows = [*rows[:size], *rows[size - 1 :]]
        total = max(1, math.ceil(len(rows) / size))
        shown = rows[(page - 1) * size : page * size]
        if quirk == "endless":
            self.paging.quirk_used = True
            total, shown = page + 1, shown or rows[-1:]
        # The numbers come back as text when the request names them.
        pages = {"type": "pages", "page": str(page), "per_page": str(size), "total_pages": total}
        return Answer(200, json={key: shown, "pages": pages, "total_count": len(rows)})

    @route("GET", "/me")
    def _me(self, call: Call) -> Answer:
        app = {"type": "app", "id_code": f"ws_{self.name}", "region": "EU"}
        return Answer(200, json={**self._admin(1), "email_verified": True, "app": app})

    def _admin(self, number: int) -> dict[str, Any]:
        email = self.person(_PEOPLE[number])
        return {"type": "admin", "id": str(number), "name": _PEOPLE[number], "email": email}

    @route("GET", "/admins", optional=("display_avatar",))
    def _admins(self, call: Call) -> Answer:
        return Answer(200, json={"admins": [self._admin(number) for number in self.teammates]})

    @route("GET", "/articles", optional=_PAGE)
    def _articles(self, call: Call) -> Answer:
        rows = sorted(self.articles, key=lambda row: -(row["updated_at"] or 0))
        return self._numbered(call, "data", rows, most=250, main=True)

    @route("GET", "/articles/{number}")
    def _one_article(self, call: Call, number: str) -> Answer:
        found = [row for row in self.articles if row["id"] == number]
        if not found or int(number) in self.broken:
            return _error(404, "not_found")
        return Answer(200, json={**found[0], "statistics": {"views": 7}})

    @route("GET", "/help_center/help_centers")
    def _help_centers(self, call: Call) -> Answer:
        url = f"https://help.{self.name}.example.test"
        centers = [{"id": "1", "website_turned_on": True, "url": url}]
        return Answer(200, json={"type": "list", "data": centers})

    @route("GET", "/internal_articles", optional=_PAGE)
    def _internals(self, call: Call) -> Answer:
        return self._numbered(call, "data", self.internal, most=50)

    @route("GET", "/internal_articles/{number}")
    def _one_internal(self, call: Call, number: str) -> Answer:
        found = [row for row in self.internal if str(row["id"]) == number]
        return Answer(200, json=found[0]) if found else _error(404, "not_found")

    @route("GET", "/content/search", query=("states", "content_types"), optional=_PAGE)
    def _content(self, call: Call) -> Answer:
        check(call.query["states"] == "published", "states is published or draft")
        check(call.query["content_types"] == "internal_article", "an unknown content type")
        rows = [
            {"type": "internal_article", "id": str(row["id"]), "title": row.get("title")}
            for row in self.internal
            if row["id"] not in self.unpublished
        ]
        return self._numbered(call, "data", rows, most=50)

    @route("POST", "/conversations/search")
    def _search(self, call: Call) -> Answer:
        asked = dict(call.json)
        check(asked.pop("sort") == {"field": "updated_at", "order": "ascending"}, "sort")
        query, pagination = asked.pop("query"), asked.pop("pagination")
        check(not asked and set(pagination) <= {"per_page", "starting_after"}, "unknown fields")
        check(query["operator"] == "AND" and len(query["value"]) <= 15, "a composite query")
        check(1 <= pagination["per_page"] <= 150, "per_page is 1 to 150")
        rows = sorted(self.conversations, key=lambda row: row["updated_at"])
        for test in query["value"]:
            name, operator, value = test["field"], test["operator"], test["value"]
            if name == "updated_at":
                check(operator == ">" and isinstance(value, int), "a time is a number")
                datetime.fromtimestamp(value)
                rows = [row for row in rows if row[name] > value]
            else:
                check((name, operator) == ("state", "="), f"an unknown search field {name}")
                rows = [row for row in rows if row[name] == value]
        shown, following = self.paging.cut(
            f"conversations {query}",
            rows,
            limit=pagination["per_page"],
            token=pagination.get("starting_after"),
        )
        # Parts come only with a single conversation.
        listed = [{k: v for k, v in row.items() if k != "parts"} for row in shown]
        pages: dict[str, Any] = {"type": "pages", "page": 1}
        if following:
            pages["next"] = {"page": 2, "starting_after": following}
        return Answer(200, json={"conversations": listed, "pages": pages})

    @route("GET", "/conversations/deleted", optional=(*_PAGE, "order"))
    def _deleted(self, call: Call) -> Answer:
        check(call.query.get("order", "desc") == "desc", "newest first")
        return self._numbered(call, "conversations", self.deleted, most=60)

    @route("GET", "/conversations/{number}", optional=("include_part_types",))
    def _one_conversation(self, call: Call, number: str) -> Answer:
        found = [row for row in self.conversations if row["id"] == number]
        if not found:
            return _error(404, "conversation_not_found")
        kinds = call.query.get("include_part_types", "").split(",")
        parts = [p for p in found[0]["parts"] if kinds == [""] or p["part_type"] in kinds]
        listed = {"type": "conversation_part.list", "conversation_parts": parts}
        return Answer(200, json={**found[0], "conversation_parts": listed})


SIMULATION = Intercom
