"""A Zendesk account with a help center."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_REFERENCE = "https://developer.zendesk.com/api-reference"
_CURSOR = ("page[size]", "page[after]")
_PEOPLE = {1: "vera", 2: "olga", 3: "gino"}


class Zendesk(Service):
    key = "zendesk"
    docs = (
        "https://developer.zendesk.com/zendesk/oas.yaml",
        f"{_REFERENCE}/help_center/help-center-api/articles/",
        f"{_REFERENCE}/help_center/help-center-api/user_segments/",
        f"{_REFERENCE}/introduction/rate-limits/",
    )
    pages = 5
    main_route = "articles"
    arrives = {  # noqa: RUF012
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }

    def __init__(self, name: str) -> None:
        # Every customer has a host of its own.
        site = f"https://{name}.zendesk.com"
        self.connect = {"subdomain": name}
        self.settings = {"history_months": 1}
        self.api_hosts = frozenset({f"{name}.zendesk.com"})
        self.sign_in = SignIn(
            docs=(
                f"{_REFERENCE}/ticketing/oauth/grant_type_tokens/",
                "https://support.zendesk.com/hc/en-us/articles/4408845965210",
            ),
            authorize_url=f"{site}/oauth/authorizations/new",
            token_url=f"{site}/oauth/tokens",
            scopes=("read",),
            exchange_extra=("scope",),
            refresh_extra=("scope",),
            rotates=True,
            expires_in=1800,
            revoke=Revoke(
                "DELETE", f"{site}/api/v2/oauth/tokens/current", "bearer", gives_back=("access",)
            ),
            answer=lambda: {"scope": "read"},
        )
        super().__init__(name)

    def seed(self) -> None:
        self.articles: list[dict[str, Any]] = []
        self.tickets: list[dict[str, Any]] = []
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.deleted: list[int] = []
        self.broken: set[int] = set()
        self.members = {10: [2], 11: [3]}
        self.open_article = self._article(self.own("Opening hours"), self.own("Nine to five"))
        self.staff_article = self._article(
            self.own("Refund rules"), self.own("Ask the boss"), segment=5
        )
        self._article(self.own("Shipping"), self.own("Three days"))
        self._article("Draft", "not published", draft=True)
        self.first = self._ticket(self.own("Broken cup"), self.own("It leaks"))
        self.second = self._ticket(self.own("Wrong colour"), self.own("Blue, not red"))
        self._ticket(self.own("Late parcel"), self.own("Where is it?"), assignee=3)
        self._ticket("Still open", "not solved yet", status="open")

    # -- data ------------------------------------------------------------------------

    def _time(self) -> str:
        return iso(self.tick() if hasattr(self, "first") else self.early())

    def _readers(self, *numbers: int) -> frozenset[str]:
        return frozenset(self.person(_PEOPLE[number]) for number in numbers)

    def _article(
        self, title: str, text: str, *, segment: int | None = None, draft: bool = False
    ) -> str:
        number = 300 + len(self.articles)
        self.articles.append(
            {
                "id": number,
                "title": title,
                "body": f"<h1>{title}</h1><p>{text}</p>",
                "draft": draft,
                "user_segment_id": segment,
                "user_segment_ids": [segment] if segment else [],
                "locale": "en-us",
                "updated_at": self._time(),
                "html_url": f"https://{self.name}.zendesk.com/hc/en-us/articles/{number}",
            }
        )
        if not draft:
            readers = self._readers(2) if segment else PUBLIC
            self.expected[f"article:{number}"] = Expect(title, readers, (text,))
        return f"article:{number}"

    def _ticket(
        self, title: str, text: str, *, status: str = "solved", assignee: int | None = None
    ) -> str:
        number = 700 + len(self.tickets) + len(self.deleted)
        now = self._time()
        self.tickets.append(
            {
                "id": number,
                "subject": title,
                "status": status,
                "priority": "normal",
                "type": "problem",
                "tags": [],
                "group_id": 10,
                "brand_id": 1,
                "assignee_id": assignee,
                "created_at": now,
                "updated_at": now,
            }
        )
        said = {"author_id": 99, "public": True, "plain_body": text, "created_at": now}
        note = {**said, "author_id": 2, "public": False, "plain_body": "internal"}
        self.comments[number] = [said, note]
        if status == "solved":
            readers = self._readers(1, 2, *([assignee] if assignee else []))
            self.expected[f"ticket:{number}"] = Expect(title, readers, (text, "Carl Customer"))
        return f"ticket:{number}"

    @staticmethod
    def _find(rows: list[dict[str, Any]], item_id: str) -> dict[str, Any]:
        return next(row for row in rows if str(row["id"]) == item_id.partition(":")[2])

    def add_item(self, title: str, text: str) -> str:
        return self._article(title, text)

    def new(self) -> None:
        super().new()
        self._ticket(self.own("New ticket"), self.own("just solved"))

    def edit(self) -> None:
        article = self._find(self.articles, self.open_article)
        article.update(body=f"<p>{self.own('Ten to four')}</p>", updated_at=self._time())
        self.expected[self.open_article] = Expect(
            article["title"], PUBLIC, (self.own("Ten to four"),)
        )
        ticket = self._find(self.tickets, self.first)
        now = self._time()
        ticket["updated_at"] = now
        said = {"author_id": 2, "public": True, "plain_body": self.own("New cup sent")}
        self.comments[ticket["id"]].append({**said, "created_at": now})
        want = self.expected[self.first]
        texts = (*want.text, self.own("New cup sent"), "Olga")
        self.expected[self.first] = Expect(want.title, want.readers, texts)

    def rename(self) -> None:
        for item_id, rows, field in (
            (self.open_article, self.articles, "title"),
            (self.first, self.tickets, "subject"),
        ):
            row = self._find(rows, item_id)
            row.update({field: self.own("Another name"), "updated_at": self._time()})
            want = self.expected[item_id]
            self.expected[item_id] = Expect(
                self.own("Another name"), want.readers, (self.own("Another name"),)
            )

    def move(self) -> None:
        """A ticket goes to another team, and one is opened again."""
        self._find(self.tickets, self.first).update(group_id=11, updated_at=self._time())
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, self._readers(1, 3), want.text)
        self._find(self.tickets, self.second).update(status="open", updated_at=self._time())
        del self.expected[self.second]

    def delete(self) -> None:
        self.articles.remove(self._find(self.articles, self.open_article))
        ticket = self._find(self.tickets, self.second)
        self.tickets.remove(ticket)
        self.deleted.append(ticket["id"])
        del self.expected[self.open_article], self.expected[self.second]

    def access_lost(self) -> None:
        self.members[10] = []
        gone = self.person("olga")
        for item_id, want in self.expected.items():
            if want.readers != PUBLIC:
                self.expected[item_id] = Expect(
                    want.title, frozenset(want.readers) - {gone}, want.text
                )

    def add_sparse(self) -> None:
        article = self._find(self.articles, self._article("", self.own("no title")))
        article.update(title=None, html_url=None, locale=None)
        item_id = f"article:{article['id']}"
        self.expected[item_id] = Expect(f"Article {article['id']}", PUBLIC, (self.own("no title"),))
        ticket = self._find(self.tickets, self._ticket(self.own("Bare"), self.own("text")))
        for name in ("priority", "type", "assignee_id"):
            ticket[name] = None

    def add_odd(self) -> None:
        odd = self._article(self.own("Odd"), self.own("readable"))
        body = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self._find(self.articles, odd)["body"] = body
        broken = self._article(self.own("Broken"), "cannot be downloaded")
        self.broken.add(int(broken.partition(":")[2]))
        self.expected[broken] = Expect(self.own("Broken"), PUBLIC)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(429, headers={"retry-after": str(seconds)}, text="Rate limit exceeded")

    def unauthorized(self) -> Answer:
        return Answer(401, json={"error": "invalid_token", "error_description": "expired"})

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"error": "RecordNotFound", "description": "Not found"})

    def _page(
        self, call: Call, name: str, rows: list[Any], *, main: bool = False, most: int = 100
    ) -> Answer:
        size = int(call.query.get("page[size]", "0"))
        check(1 <= size <= most, f"page[size] is 1 to {most}")
        shown, following = self.paging.cut(
            f"{call.path} {call.query.get('query')}",
            rows,
            limit=size,
            token=call.query.get("page[after]"),
            main=main,
        )
        meta = {"has_more": following is not None, "after_cursor": following}
        link = f"https://{self.name}.zendesk.com{call.path}?cursor" if following else None
        return Answer(200, json={name: shown, "meta": meta, "links": {"next": link}})

    @route("GET", "/api/v2/users/me")
    def _me(self, call: Call) -> Answer:
        return Answer(200, json={"user": {"id": 1, "role": "admin"}})

    @route("GET", "/api/v2/help_center/articles", optional=(*_CURSOR, "sort_by", "sort_order"))
    def _articles(self, call: Call) -> Answer:
        return self._page(call, "articles", self.articles, main=True)

    @route("GET", "/api/v2/help_center/articles/{number}")
    def _one_article(self, call: Call, number: str) -> Answer:
        found = [row for row in self.articles if str(row["id"]) == number]
        if not found or int(number) in self.broken:
            return self._missing()
        return Answer(200, json={"article": found[0]})

    @route("GET", "/api/v2/help_center/user_segments/5")
    def _segment(self, call: Call) -> Answer:
        segment = {"id": 5, "user_type": "staff", "group_ids": [10], "tags": [], "or_tags": []}
        return Answer(200, json={"user_segment": segment})

    @route("GET", "/api/v2/search/export", query=("query", "filter[type]"), optional=_CURSOR)
    def _search(self, call: Call) -> Answer:
        check(call.query["filter[type]"] == "ticket", "filter[type] is ticket")
        tests: list[Callable[[dict[str, Any]], bool]] = []
        states: set[str] = set()
        for term in call.query["query"].split(" "):
            if term.startswith(("updated>", "updated<")):
                moment = datetime.fromisoformat(term[8:])
                check(moment.tzinfo is not None, "a time without a zone")
                tests.append(self._compare(moment, after=term[7] == ">"))
            else:
                name, _, value = term.partition(":")
                check(name == "status", f"an unknown search term {term}")
                states.add(value)
        rows = [
            {**ticket, "result_type": "ticket"}
            for ticket in self.tickets
            if all(test(ticket) for test in tests) and (not states or ticket["status"] in states)
        ]
        return self._page(call, "results", rows, most=1000)

    @staticmethod
    def _compare(moment: datetime, *, after: bool) -> Callable[[dict[str, Any]], bool]:
        def test(ticket: dict[str, Any]) -> bool:
            updated = datetime.fromisoformat(ticket["updated_at"])
            return updated > moment if after else updated < moment

        return test

    @route("GET", "/api/v2/deleted_tickets", optional=(*_CURSOR, "sort_by", "sort_order"))
    def _deleted(self, call: Call) -> Answer:
        when = iso(datetime.now(UTC) - timedelta(seconds=1))
        rows = [{"id": number, "deleted_at": when} for number in self.deleted]
        return self._page(call, "deleted_tickets", rows)

    @route("GET", "/api/v2/tickets/{number}")
    def _one_ticket(self, call: Call, number: str) -> Answer:
        found = [row for row in self.tickets if str(row["id"]) == number]
        return Answer(200, json={"ticket": found[0]}) if found else self._missing()

    @route("GET", "/api/v2/tickets/{number}/comments", optional=(*_CURSOR, "include", "sort"))
    def _comments(self, call: Call, number: str) -> Answer:
        if int(number) not in self.comments:
            return self._missing()
        return self._page(call, "comments", self.comments[int(number)])

    def _user(self, number: int) -> dict[str, Any]:
        if number == 99:
            return {"id": 99, "name": "Carl Customer", "role": "end-user", "active": True}
        return {
            "id": number,
            "name": _PEOPLE[number].title(),
            "role": "admin" if number == 1 else "agent",
            "active": True,
            "suspended": False,
            "ticket_restriction": None,
            "custom_role_id": None,
            "tags": [],
        }

    def _identities(self, numbers: list[int]) -> list[dict[str, Any]]:
        known = {"type": "email", "primary": True, "verified": True}
        return [
            {**known, "user_id": number, "value": self.person(_PEOPLE[number])}
            for number in numbers
            if number in _PEOPLE
        ]

    @route("GET", "/api/v2/users", optional=(*_CURSOR, "role[]", "include"))
    def _staff(self, call: Call) -> Answer:
        check(call.query["role[]"] == "agent,admin", "only staff is asked for")
        check(call.query["include"] == "identities", "an unknown sideload")
        answer = self._page(call, "users", [self._user(number) for number in _PEOPLE])
        return Answer(200, json={**answer.json(), "identities": self._identities([*_PEOPLE])})

    @route("GET", "/api/v2/users/show_many", query=("ids",), optional=("include",))
    def _some_users(self, call: Call) -> Answer:
        ids = [int(number) for number in call.query["ids"].split(",")]
        check(len(ids) <= 100, "at most 100 users")
        users = [self._user(number) for number in ids]
        return Answer(200, json={"users": users, "identities": self._identities(ids)})

    @route("GET", "/api/v2/groups/{group}")
    def _group(self, call: Call, group: str) -> Answer:
        if int(group) not in self.members:
            return self._missing()
        return Answer(200, json={"group": {"id": int(group), "is_public": False, "deleted": False}})

    @route("GET", "/api/v2/groups/{group}/memberships", optional=_CURSOR)
    def _memberships(self, call: Call, group: str) -> Answer:
        rows = [{"user_id": user, "group_id": int(group)} for user in self.members[int(group)]]
        return self._page(call, "group_memberships", rows)


SIMULATION = Zendesk
