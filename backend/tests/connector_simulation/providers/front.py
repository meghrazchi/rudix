"""A company at Front: two knowledge bases, two shared inboxes, and one individual inbox."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_REF = "https://dev.frontapp.com/reference"
_DOCS = "https://dev.frontapp.com/docs"
_PAGE = ("limit", "page_token")
_PEOPLE = {"tea_1": "vera", "tea_2": "olga", "tea_3": "gino"}
_STATUSES = {"assigned", "unassigned", "archived", "trashed"}


def _error(status: int, title: str, **headers: str) -> Answer:
    body = {"_error": {"status": status, "title": title, "message": "simulated"}}
    return Answer(status, json=body, headers=headers)


def _refresh_expiry() -> dict[str, Any]:
    return {"expires_at": int(time.time()) + 3600}


class Front(Service):
    key = "front"
    docs = (
        f"{_REF}/list-knowledge-bases",
        f"{_REF}/get-a-knowledge-base-with-content-in-default-locale",
        f"{_REF}/list-categories-in-a-knowledge-base",
        f"{_REF}/list-articles-in-a-knowledge-base",
        f"{_REF}/get-knowledge-base-article-with-content-in-default-locale",
        f"{_REF}/list-inboxes",
        f"{_REF}/get-inbox",
        f"{_REF}/list-inbox-access",
        f"{_REF}/list-inbox-conversations",
        f"{_REF}/get-conversation-by-id",
        f"{_REF}/list-conversation-inboxes",
        f"{_REF}/list-conversation-messages",
        f"{_REF}/list-conversation-comments",
        f"{_REF}/list-teammates",
        f"{_REF}/api-token-details",
        f"{_DOCS}/rate-limiting",
    )
    sign_in = SignIn(
        docs=(f"{_DOCS}/oauth", f"{_DOCS}/create-and-manage-apps"),
        authorize_url="https://app.frontapp.com/oauth/authorize",
        token_url="https://app.frontapp.com/oauth/token",
        scopes=(),
        client_auth="basic",
        # Front says when the token ends, not how long it lasts.
        expires_in=None,
        answer=_refresh_expiry,
    )
    api_hosts = frozenset({"api2.frontapp.com"})
    pages = 7
    main_route = "articles"
    narrows = True
    arrives = dict.fromkeys(
        ("edit", "new", "rename", "move", "delete", "access_lost"), Arrives.next
    )

    def seed(self) -> None:
        self.settings = {
            "sources": ["knowledge_base", "inb_sup", "inb_sales"],
            "internal_articles_for_all_teammates": True,
            "external_articles_for_everyone": True,
        }
        self.inboxes: dict[str, dict[str, Any]] = {
            "inb_sup": {"name": "Support", "private": False, "members": ["tea_1", "tea_2"]},
            "inb_sales": {"name": "Sales", "private": False, "members": ["tea_3"]},
            "inb_vera": {"name": "Vera", "private": True, "members": ["tea_1"]},
        }
        self.bases = {
            "knb_1": {"type": "external", "status": "published"},
            "knb_2": {"type": "internal", "status": "published"},
            "knb_3": {"type": "external", "status": "unpublished"},
        }
        self.categories = {
            "kbc_1": {"base": "knb_1", "hidden": False, "parent": None},
            "kbc_2": {"base": "knb_1", "hidden": True, "parent": None},
            "kbc_3": {"base": "knb_1", "hidden": False, "parent": "kbc_2"},
        }
        self.articles: dict[str, dict[str, Any]] = {}
        self.conversations: dict[str, dict[str, Any]] = {}
        self.broken: set[str] = set()
        self.number = 0
        self.live = False
        self.first = self._article("knb_1", self.own("Opening hours"), self.own("Nine to five"))
        self.second = self._article("knb_1", self.own("Shipping"), self.own("Three days"))
        self.limited = self._article(
            "knb_1", self.own("Partner prices"), self.own("Ask Olga"), category="kbc_3"
        )
        self.inside = self._article("knb_2", self.own("Refund rules"), self.own("Ask the boss"))
        self._article("knb_1", "Unfinished", "nobody reads this", status="draft")
        self._article("knb_3", "Offline", "not published")
        self.talk = self._conversation(self.own("Broken cup"), self.own("It leaks"), "inb_sup")
        self.other_talk = self._conversation(
            self.own("Late parcel"), self.own("Where is it"), "inb_sup"
        )
        self.sale = self._conversation(self.own("Big order"), self.own("A thousand"), "inb_sales")
        # None of these may ever be read.
        self.never = [
            self._conversation("My doctor", "private mail", "inb_vera", shared=False),
            self._conversation("Also mine", "private mail", "inb_sup", also="inb_vera"),
            self._conversation("Secret", "private mail", "inb_sup", private=True),
            self._conversation("Team chat", "private mail", "inb_sup", kind="discussion"),
        ]
        self.live = True

    # -- data ------------------------------------------------------------------------

    def _now(self) -> float:
        return (self.tick() if self.live else self.early()).timestamp()

    def _next(self, prefix: str) -> str:
        self.number += 1
        return f"{prefix}_{self.number}x"

    def _readers(self, *inboxes: str) -> frozenset[str]:
        return frozenset(
            self.person(_PEOPLE[member])
            for inbox in inboxes
            for member in self.inboxes[inbox]["members"]
        )

    @property
    def _team(self) -> frozenset[str]:
        return frozenset(self.person(name) for name in _PEOPLE.values())

    def _article(
        self,
        base: str,
        title: str,
        text: str,
        *,
        category: str | None = None,
        status: str = "published",
    ) -> str:
        number = self._next("kba")
        self.articles[number] = {
            "base": base,
            "category": category or ("kbc_1" if base == "knb_1" else None),
            "name": title,
            "content": f"<h1>{title}</h1><p>{text}</p>",
            "status": status,
            "updated_at": self._now(),
        }
        item_id = f"article:{number}"
        if status == "published" and self.bases[base]["status"] == "published":
            public = base == "knb_1" and category is None
            self.expected[item_id] = Expect(title, PUBLIC if public else self._team, (text,))
        return item_id

    def _conversation(
        self,
        title: str,
        text: str,
        inbox: str,
        *,
        shared: bool = True,
        also: str = "",
        private: bool = False,
        kind: str = "conversation",
    ) -> str:
        number = self._next("cnv")
        self.conversations[number] = {
            "subject": title,
            "type": kind,
            "status": "assigned",
            "is_private": private,
            "inboxes": [inbox, *([also] if also else [])],
            "updated_at": self._now(),
            "messages": [],
        }
        self._message(number, text)
        item_id = f"conversation:{number}"
        if shared and not also and not private and kind == "conversation":
            want = Expect(title, self._readers(inbox), (text, "Customer"))
            self.expected[item_id] = want
        return item_id

    def _message(self, number: str, text: str) -> None:
        talk = self.conversations[number]
        when = self._now()
        sent = {"id": self._next("msg"), "created_at": when, "is_inbound": True, "type": "email"}
        talk["messages"].append({**sent, "body": f"<p>{text}</p>", "draft_mode": None})
        talk["updated_at"] = when

    def _draft(self, number: str) -> None:
        talk = self.conversations[number]
        talk["messages"].append(
            {
                "id": self._next("msg"),
                "created_at": self._now(),
                "is_inbound": False,
                "body": "<p>a private draft</p>",
                "draft_mode": "private",
            }
        )

    def _art(self, item_id: str) -> dict[str, Any]:
        return self.articles[item_id.partition(":")[2]]

    def _talk(self, item_id: str) -> dict[str, Any]:
        return self.conversations[item_id.partition(":")[2]]

    def add_item(self, title: str, text: str) -> str:
        return self._article("knb_1", title, text)

    def new(self) -> None:
        super().new()
        self._conversation(self.own("New question"), self.own("just asked"), "inb_sales")

    def edit(self) -> None:
        text = self.own("Ten to four")
        article = self._art(self.first)
        article.update(content=f"<p>{text}</p>", updated_at=self._now())
        self.expected[self.first] = Expect(article["name"], PUBLIC, (text,))
        number = self.talk.partition(":")[2]
        self._message(number, self.own("A new cup is sent"))
        self._draft(number)
        want = self.expected[self.talk]
        texts = (*want.text, self.own("A new cup is sent"))
        self.expected[self.talk] = Expect(want.title, want.readers, texts)

    def rename(self) -> None:
        name = self.own("Another name")
        self._art(self.first).update(name=name, updated_at=self._now())
        self._talk(self.talk).update(subject=name, updated_at=self._now())
        for item_id in (self.first, self.talk):
            want = self.expected[item_id]
            self.expected[item_id] = Expect(name, want.readers, want.text)

    def move(self) -> None:
        """An article goes into a hidden category, a conversation to the other inbox."""
        self._art(self.second).update(category="kbc_2", updated_at=self._now())
        want = self.expected[self.second]
        self.expected[self.second] = Expect(want.title, self._team, want.text)
        self._talk(self.talk).update(inboxes=["inb_sales"], updated_at=self._now())
        want = self.expected[self.talk]
        self.expected[self.talk] = Expect(want.title, self._readers("inb_sales"), want.text)

    def delete(self) -> None:
        """An article is unpublished, one deleted; a conversation goes to an individual
        inbox and one to the trash."""
        self._art(self.first).update(status="draft", updated_at=self._now())
        del self.articles[self.inside.partition(":")[2]]
        self._talk(self.talk).update(inboxes=["inb_vera"], updated_at=self._now())
        self._talk(self.sale).update(status="deleted", updated_at=self._now())
        for item_id in (self.first, self.inside, self.talk, self.sale):
            del self.expected[item_id]

    def access_lost(self) -> None:
        before = self._readers("inb_sup")
        self.inboxes["inb_sup"]["members"].remove("tea_2")
        for item_id, want in self.expected.items():
            if want.readers == before:
                readers = self._readers("inb_sup")
                self.expected[item_id] = Expect(want.title, readers, want.text)

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Only for the team")
        self._art(self.first).update(
            content=f"<p>{secret}</p>", category="kbc_2", updated_at=self._now()
        )
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, self._team, (secret,))
        return secret

    def add_sparse(self) -> None:
        item = self._article("knb_1", "", self.own("no title"))
        article = self._art(item)
        article.update(updated_at=None, category=None)
        self.expected[item] = Expect("Article", PUBLIC, (self.own("no title"),))
        item = self._conversation("", self.own("bare"), "inb_sup")
        self._talk(item)["updated_at"] = None
        readers = self._readers("inb_sup")
        self.expected[item] = Expect("Conversation", readers, (self.own("bare"),))

    def add_odd(self) -> None:
        odd = self._article("knb_1", self.own("Odd"), self.own("readable"))
        html = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self._art(odd)["content"] = html
        broken = self._article("knb_1", self.own("Broken"), "cannot be read")
        self.broken.add(broken.partition(":")[2])
        del self.expected[broken]

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return _error(429, "Too Many Requests", **{"retry-after": str(seconds)})

    def unauthorized(self) -> Answer:
        return _error(401, "Unauthenticated")

    def _list(self, call: Call, rows: list[Any], *, main: bool = False) -> Answer:
        size = int(call.query.get("limit", "50"))
        check(1 <= size <= 100, "limit is 1 to 100")
        shown, following = self.paging.cut(
            call.path, rows, limit=size, token=call.query.get("page_token"), main=main
        )
        link = None
        if following:
            # Front writes the address of the company into its links.
            query = urlencode({"limit": size, "page_token": following})
            link = f"https://{self.name}.api.frontapp.com{call.path}?{query}"
        return Answer(200, json={"_results": shown, "_pagination": {"next": link}})

    @staticmethod
    def _all(rows: list[Any]) -> Answer:
        return Answer(200, json={"_results": rows, "_links": {}})

    def _link(self, path: str) -> str:
        return f"https://{self.name}.api.frontapp.com{path}"

    @route("GET", "/me")
    def _me(self, call: Call) -> Answer:
        return Answer(200, json={"id": f"cmp_{self.name}", "name": "A company", "_links": {}})

    def _mate(self, number: str, kind: str = "user", blocked: bool = False) -> dict[str, Any]:
        name = _PEOPLE.get(number, number.replace("_", ""))
        return {
            "id": number,
            "email": self.person(name),
            "type": kind,
            "is_blocked": blocked,
            "is_admin": number == "tea_1",
        }

    def _mates(self, numbers: list[str]) -> list[dict[str, Any]]:
        others = [self._mate("tea_8", "visitor"), self._mate("tea_9", blocked=True)]
        return [*(self._mate(number) for number in numbers), *others]

    @route("GET", "/teammates")
    def _teammates(self, call: Call) -> Answer:
        return self._all(self._mates(list(_PEOPLE)))

    def _inbox_row(self, number: str) -> dict[str, Any]:
        inbox = self.inboxes[number]
        return {
            "id": number,
            "name": inbox["name"],
            "is_private": inbox["private"],
            "is_public": False,
        }

    @route("GET", "/inboxes")
    def _all_inboxes(self, call: Call) -> Answer:
        return self._all([self._inbox_row(number) for number in self.inboxes])

    @route("GET", "/inboxes/{number}")
    def _inbox(self, call: Call, number: str) -> Answer:
        if number not in self.inboxes:
            return _error(404, "Not found")
        return Answer(200, json=self._inbox_row(number))

    @route("GET", "/inboxes/{number}/teammates")
    def _inbox_teammates(self, call: Call, number: str) -> Answer:
        check(not self.inboxes[number]["private"], "private mail is never asked about")
        return self._all(self._mates(self.inboxes[number]["members"]))

    def _conversation_row(self, number: str) -> dict[str, Any]:
        talk = self.conversations[number]
        last = talk["messages"][-1]["id"]
        row = {
            "id": number,
            "type": talk["type"],
            "subject": talk["subject"],
            "status": talk["status"],
            "is_private": talk["is_private"],
            "_links": {"related": {"last_message": self._link(f"/messages/{last}")}},
        }
        if talk["updated_at"] is not None:
            row["updated_at"] = talk["updated_at"]
        return row

    @route("GET", "/inboxes/{number}/conversations", optional=(*_PAGE, "q[statuses][]"))
    def _inbox_conversations(self, call: Call, number: str) -> Answer:
        check(not self.inboxes[number]["private"], "an individual inbox is never listed")
        asked = set(call.query.get("q[statuses][]", "").split(",")) - {""}
        check(asked <= _STATUSES, "an unknown status")
        rows = [
            self._conversation_row(key)
            for key, talk in self.conversations.items()
            if number in talk["inboxes"]
            and (talk["status"] in asked if asked else talk["status"] != "deleted")
        ]
        return self._list(call, rows)

    @route("GET", "/conversations/{number}")
    def _one_conversation(self, call: Call, number: str) -> Answer:
        if number not in self.conversations:
            return _error(404, "Not found")
        return Answer(200, json=self._conversation_row(number))

    @route("GET", "/conversations/{number}/inboxes")
    def _conversation_inboxes(self, call: Call, number: str) -> Answer:
        return self._all([self._inbox_row(i) for i in self.conversations[number]["inboxes"]])

    def _readable(self, number: str) -> dict[str, Any]:
        item_id = f"conversation:{number}"
        check(item_id not in getattr(self, "never", ()), "private mail was read")
        inboxes = self.conversations[number]["inboxes"]
        check(not any(self.inboxes[i]["private"] for i in inboxes), "private mail was read")
        return self.conversations[number]

    @route("GET", "/conversations/{number}/messages", optional=(*_PAGE, "sort_by", "sort_order"))
    def _messages(self, call: Call, number: str) -> Answer:
        check(call.query.get("sort_by", "created_at") == "created_at", "sort_by")
        check(call.query.get("sort_order", "asc") in ("asc", "desc"), "sort_order")
        return self._list(call, self._readable(number)["messages"])

    @route("GET", "/conversations/{number}/comments")
    def _comments(self, call: Call, number: str) -> Answer:
        self._readable(number)
        return self._all([{"id": "com_1", "body": "a secret remark", "posted_at": 1.0}])

    @route("GET", "/knowledge_bases")
    def _knowledge_bases(self, call: Call) -> Answer:
        rows = [{"id": key, "type": base["type"]} for key, base in self.bases.items()]
        return self._all(rows)

    @route("GET", "/knowledge_bases/{number}/content")
    def _knowledge_base(self, call: Call, number: str) -> Answer:
        return Answer(200, json={"id": number, "name": "Help", **self.bases[number]})

    def _category_link(self, number: str | None) -> str | None:
        return None if number is None else self._link(f"/knowledge_base_categories/{number}")

    @route("GET", "/knowledge_bases/{number}/categories", optional=_PAGE)
    def _categories(self, call: Call, number: str) -> Answer:
        rows = [
            {
                "id": key,
                "is_hidden": row["hidden"],
                "_links": {"related": {"parent_category": self._category_link(row["parent"])}},
            }
            for key, row in self.categories.items()
            if row["base"] == number
        ]
        return self._list(call, rows)

    def _article_row(self, number: str) -> dict[str, Any]:
        article = self.articles[number]
        related = {
            "knowledge_base": self._link(f"/knowledge_bases/{article['base']}"),
            "category": self._category_link(article["category"]),
        }
        row = {"id": number, "locales": ["en"], "_links": {"related": related}}
        if article["updated_at"] is not None:
            row["updated_at"] = article["updated_at"]
        return row

    @route("GET", "/knowledge_bases/{number}/articles", optional=_PAGE)
    def _articles(self, call: Call, number: str) -> Answer:
        rows = [
            self._article_row(key)
            for key, article in self.articles.items()
            if article["base"] == number
        ]
        return self._list(call, rows, main=number == "knb_1")

    @route("GET", "/knowledge_base_articles/{number}/content")
    def _article_content(self, call: Call, number: str) -> Answer:
        if number not in self.articles or number in self.broken:
            return _error(404, "Not found")
        article = self.articles[number]
        row = self._article_row(number)
        row.update({k: article[k] for k in ("name", "content", "status")})
        return Answer(200, json={**row, "locale": "en", "attachments": []})


SIMULATION = Front
