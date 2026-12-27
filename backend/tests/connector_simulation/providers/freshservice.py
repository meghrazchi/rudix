"""A Freshservice account with two workspaces, a knowledge base, and tickets."""
# ruff: noqa: RUF012

from __future__ import annotations

import base64
from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import PUBLIC, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://api.freshservice.com/"
# The documented pages of the reference are sections of one page.
_AGENTS = {1: "vera", 2: "olga", 3: "gino"}
_REQUESTERS = {11: "nils", 12: "rosa"}
_PAGED = ("page", "per_page")


class AgentKey(SignInServer):
    """The API key of one agent: no browser, no refresh, nothing to give back."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        """The agent resets the key."""
        self.generation += 1
        self.access = f"simulated-placeholder-{self.tag}-{self.generation}-end"
        self.active = True

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        return [
            f"simulated-placeholder-{self.tag}-{number}-end"
            for number in range(1, self.generation + 1)
        ]


class Freshservice(Service):
    key = "freshservice"
    docs = (
        f"{_API}#authentication",
        f"{_API}#pagination",
        f"{_API}#ratelimit",
        f"{_API}#workspaces",
        f"{_API}#solution_category",
        f"{_API}#solution_folder",
        f"{_API}#solution_article",
        f"{_API}#view_a_ticket",
        f"{_API}#view_list_of_tickets",
        f"{_API}#list_all_conversations_of_a_ticket",
        f"{_API}#list_all_agents",
        f"{_API}#view_a_requester",
        f"{_API}#list_members_of_requester_group",
    )
    settings = {"workspaces": ["2"], "include_tickets": True, "history_months": 1}
    pages = 11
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
    unsupported = {"refresh": "an API key does not expire and has no refresh"}

    def __init__(self, name: str) -> None:
        # Every customer has a host of its own.
        self.api_hosts = frozenset({f"{name}.freshservice.com"})
        self.sign_in = SignIn(
            docs=(f"{_API}#authentication",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: AgentKey = AgentKey(name, self.sign_in)
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]
        self.shifted: dict[str, int] = {}

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {"subdomain": self.name, "api_key": wrong or self.auth.access}

    # -- sign-in -----------------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        return call.host in self.api_hosts

    def is_signed_in(self, call: Call) -> bool:
        pair = base64.b64encode(f"{self.auth.access}:X".encode()).decode()
        return self.auth.active and call.headers.get("authorization") == f"Basic {pair}"

    def unauthorized(self) -> Answer:
        return Answer(401, json={"code": "invalid_credentials", "message": "not authenticated"})

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(429, headers={"retry-after": str(seconds)}, json={})

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.workspaces = [
            {
                "id": number,
                "name": title,
                "type": "workspace",
                "state": "active",
                "restricted": False,
                "primary": number == 2,
            }
            for number, title in ((2, "IT"), (3, "HR"))
        ]
        self.categories: list[dict[str, Any]] = [
            {"id": 10, "name": "Help", "workspace_id": 2, "visible_in_portals": [1]},
            {"id": 11, "name": "People", "workspace_id": 3, "visible_in_portals": [1]},
        ]
        self.folders: list[dict[str, Any]] = [
            self._folder(20, 1),
            self._folder(21, 3),
            {**self._folder(22, 1), "parent": 21},
            self._folder(23, 4, department_ids=[40]),
            self._folder(24, 5, group_ids=[50]),
            self._folder(25, 6, requester_group_ids=[60]),
            {**self._folder(30, 1), "category_id": 11, "workspace_id": 3},
        ]
        self.articles: list[dict[str, Any]] = []
        self.tickets: list[dict[str, Any]] = []
        self.conversations: dict[int, list[dict[str, Any]]] = {}
        self.member_of = {1: [], 2: [50], 3: [50]}
        self.departments = {11: [40], 12: []}
        self.group_members = {60: [12]}
        self.broken: set[int] = set()
        self.open_article = self._article(self.own("Opening hours"), self.own("Nine to five"))
        self._article(self.own("Shipping"), self.own("Three days"))
        self._article(self.own("Returns"), self.own("Two weeks"))
        self._article("Draft", "not published", status=1)
        self._article("Waiting", "not approved", approval=0)
        self._article(self.own("Refund rules"), self.own("Ask the boss"), folder=21)
        # Visible to everyone itself, below a folder for agents.
        self._article(self.own("Escalation"), self.own("Call Vera"), folder=22)
        self._article(self.own("Payroll"), self.own("On Friday"), folder=23)
        self._article(self.own("Server room"), self.own("Code word"), folder=24)
        self._article(self.own("Branches"), self.own("Keys at noon"), folder=25)
        self._article("Salaries", "another workspace", folder=30)
        self.first = self._ticket(self.own("Broken cup"), self.own("It leaks"))
        self.second = self._ticket(self.own("Wrong colour"), self.own("Blue, not red"))
        self._ticket(self.own("Late parcel"), self.own("Where is it?"), responder=1)
        self._ticket("Still open", "not solved yet", status=2)
        self._ticket("For HR", "another workspace", workspace=3)

    def _folder(self, number: int, visibility: int, **extra: Any) -> dict[str, Any]:
        return {
            "id": number,
            "name": f"Folder {number}",
            "category_id": 10,
            "workspace_id": 2,
            "visibility": visibility,
            "approval_settings": None,
            "deleted": False,
            "parent": None,
            **extra,
        }

    def _time(self) -> str:
        return iso(self.tick() if hasattr(self, "first") else self.early())

    def _people(self, *names: str) -> frozenset[str]:
        return frozenset(self.person(name) for name in names)

    def _readers(self, folder: int) -> frozenset[str] | str:
        everyone_in_it = self._people("vera", "olga")
        return {
            20: PUBLIC,
            21: everyone_in_it,
            22: everyone_in_it,
            23: self._people("nils"),
            24: self._people("olga"),
            25: self._people("rosa"),
        }[folder]

    def _article(
        self,
        title: str,
        text: str,
        *,
        folder: int = 20,
        status: int = 2,
        approval: int | None = None,
    ) -> str:
        number = 300 + len(self.articles)
        workspace = 3 if folder == 30 else 2
        self.articles.append(
            {
                "id": number,
                "title": title,
                "description": f"<h2>{title}</h2><p>{text}</p>",
                "description_text": f"{title} {text}",
                "status": status,
                "approval_status": approval,
                "folder_id": folder,
                "category_id": 11 if folder == 30 else 10,
                "workspace_id": workspace,
                "url": None,
                "deleted": False,
                "updated_at": self._time(),
            }
        )
        if status == 2 and approval is None and workspace == 2:
            self.expected[f"article:{number}"] = Expect(title, self._readers(folder), (text,))
        return f"article:{number}"

    def _ticket(
        self,
        title: str,
        text: str,
        *,
        status: int = 4,
        responder: int = 2,
        workspace: int = 2,
    ) -> str:
        number = 700 + len(self.tickets)
        now = self._time()
        self.tickets.append(
            {
                "id": number,
                "subject": title,
                "description": f"<div>{text}</div>",
                "description_text": text,
                "status": status,
                "priority": 1,
                "type": "Incident",
                "group_id": 50,
                "responder_id": responder,
                "requester_id": 11,
                "workspace_id": workspace,
                "spam": False,
                "deleted": False,
                "created_at": now,
                "updated_at": now,
            }
        )
        said = {"id": number * 10, "body_text": "Any news?", "incoming": True, "private": False}
        note = {"id": number * 10 + 1, "body_text": "internal", "incoming": False, "private": True}
        self.conversations[number] = [
            {**said, "source": 0, "created_at": now},
            {**note, "source": 2, "created_at": now},
        ]
        if status == 4 and workspace == 2:
            readers = self._people(_AGENTS[responder], "nils")
            self.expected[f"ticket:{number}"] = Expect(title, readers, (text, "Any news?"))
        return f"ticket:{number}"

    @staticmethod
    def _find(rows: list[dict[str, Any]], item_id: str | int) -> dict[str, Any]:
        number = str(item_id).rpartition(":")[2]
        return next(row for row in rows if str(row["id"]) == number)

    def add_item(self, title: str, text: str) -> str:
        return self._article(title, text)

    def new(self) -> None:
        super().new()
        self._ticket(self.own("New ticket"), self.own("just resolved"))

    def _say(self, item_id: str, text: str) -> None:
        ticket = self._find(self.tickets, item_id)
        now = self._time()
        ticket["updated_at"] = now
        said = self.conversations[ticket["id"]]
        entry = {"id": ticket["id"] * 10 + len(said), "body_text": text, "private": False}
        said.append({**entry, "incoming": False, "source": 0, "created_at": now})

    def edit(self) -> None:
        article = self._find(self.articles, self.open_article)
        body = f"<p>{self.own('Ten to four')}</p>"
        article.update(description=body, updated_at=self._time())
        self.expected[self.open_article] = Expect(
            article["title"], PUBLIC, (self.own("Ten to four"),)
        )
        self._say(self.first, self.own("New cup sent"))
        want = self.expected[self.first]
        self.expected[self.first] = Expect(
            want.title, want.readers, (*want.text, self.own("New cup sent"))
        )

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
        """An article goes to a folder for agents, a ticket to another agent, one reopens."""
        self._find(self.articles, self.open_article).update(folder_id=21)
        want = self.expected[self.open_article]
        self.expected[self.open_article] = Expect(want.title, self._readers(21), want.text)
        self._find(self.tickets, self.first).update(responder_id=1, updated_at=self._time())
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, self._people("vera", "nils"), want.text)
        self._find(self.tickets, self.second).update(status=2, updated_at=self._time())
        del self.expected[self.second]

    def delete(self) -> None:
        self.articles.remove(self._find(self.articles, self.open_article))
        self._find(self.tickets, self.second).update(deleted=True, updated_at=self._time())
        del self.expected[self.open_article], self.expected[self.second]

    def access_lost(self) -> None:
        """An agent leaves the group and a requester the department."""
        self.member_of[2] = []
        self.departments[11] = []
        for item_id, want in list(self.expected.items()):
            if item_id.startswith("article:"):
                folder = self._find(self.articles, item_id)["folder_id"]
                if folder in (23, 24):
                    self.expected[item_id] = Expect(want.title, frozenset(), want.text)

    def restricts(self) -> str:
        return self.open_article

    def restrict(self) -> str:
        secret = self.own("Secret price")
        article = self._find(self.articles, self.open_article)
        article.update(description=f"<p>{secret}</p>", folder_id=21, updated_at=self._time())
        want = self.expected[self.open_article]
        self.expected[self.open_article] = Expect(want.title, self._readers(21), (secret,))
        return secret

    def add_sparse(self) -> None:
        article = self._find(self.articles, self._article("", self.own("no title")))
        article.update(title=None, description_text=None, updated_at=None)
        item_id = f"article:{article['id']}"
        self.expected[item_id] = Expect(f"Article {article['id']}", PUBLIC, (self.own("no title"),))
        ticket = self._find(self.tickets, self._ticket(self.own("Bare"), self.own("text")))
        for name in ("priority", "type", "description"):
            ticket[name] = None

    def add_odd(self) -> None:
        odd = self._article(self.own("Odd"), self.own("readable"))
        body = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self._find(self.articles, odd)["description"] = body
        broken = self._article(self.own("Broken"), "cannot be downloaded")
        self.broken.add(int(broken.partition(":")[2]))
        self.expected[broken] = Expect(self.own("Broken"), PUBLIC)

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={})

    def _page(self, call: Call, key: str, rows: list[Any], *, main: bool = False) -> Answer:
        """``page`` and ``per_page``; the ``link`` header is there when another page follows."""
        page = int(call.query.get("page", "1"))
        size = int(call.query.get("per_page", "30"))
        check(page >= 1, "page starts at 1")
        check(1 <= size <= 100, "per_page is at most 100")
        size = min(size, self.paging.cap)
        start = (page - 1) * size
        quirk = self.paging.quirk if main else ""
        listing = f"{call.path} {sorted(call.query.items() - {('page', str(page))})}"
        shown: list[Any] | None = None
        if quirk == "endless":
            self.paging.quirk_used = True
            shown = rows[start : start + size] or rows[:size]
        elif quirk == "empty_page" and not self.paging.quirk_used:
            # An empty page with a next one; everything moves one page back.
            self.paging.quirk_used = True
            self.shifted[listing] = size
            shown = []
        elif quirk == "repeated_item" and not self.paging.quirk_used and len(rows) > size:
            self.paging.quirk_used = True
            self.shifted[listing] = 1
            shown = rows[:size]
        start -= self.shifted.get(listing, 0) if page > 1 else 0
        more = start + size < len(rows)
        if shown is None:
            shown = rows[start : start + size]
        else:
            more = True
        headers = {}
        if more:
            address = f"https://{self.name}.freshservice.com{call.path}?page={page + 1}"
            headers["link"] = f'<{address}>; rel="next"'
        return Answer(200, json={key: shown}, headers=headers)

    def _one(self, key: str, rows: list[dict[str, Any]], number: str) -> Answer:
        found = [row for row in rows if str(row["id"]) == number]
        return Answer(200, json={key: found[0]}) if found else self._missing()

    @route("GET", "/api/v2/workspaces", optional=_PAGED)
    def _workspaces(self, call: Call) -> Answer:
        return self._page(call, "workspaces", self.workspaces)

    @route("GET", "/api/v2/solutions/categories", optional=(*_PAGED, "workspace_id"))
    def _categories(self, call: Call) -> Answer:
        # Without a workspace only the primary one is listed.
        workspace = call.query.get("workspace_id", "2")
        rows = [row for row in self.categories if str(row["workspace_id"]) == workspace]
        return self._page(call, "categories", rows)

    @route("GET", "/api/v2/solutions/categories/{number}")
    def _category(self, call: Call, number: str) -> Answer:
        return self._one("category", self.categories, number)

    @staticmethod
    def _shown(folder: dict[str, Any]) -> dict[str, Any]:
        """The documented folder has no field that names its parent."""
        return {key: value for key, value in folder.items() if key != "parent"}

    @route("GET", "/api/v2/solutions/folders", query=("category_id",), optional=_PAGED)
    def _category_folders(self, call: Call) -> Answer:
        rows = [
            self._shown(row)
            for row in self.folders
            if str(row["category_id"]) == call.query["category_id"] and row["parent"] is None
        ]
        return self._page(call, "folders", rows)

    @route("GET", "/api/v2/solutions/folders/{number}")
    def _folder_one(self, call: Call, number: str) -> Answer:
        return self._one("folder", [self._shown(row) for row in self.folders], number)

    @route("GET", "/api/v2/solutions/folders/{number}/sub-folders")
    def _subfolders(self, call: Call, number: str) -> Answer:
        rows = [
            {"id": row["id"], "name": row["name"], "ancestry": str(row["parent"])}
            for row in self.folders
            if str(row["parent"]) == number
        ]
        return Answer(200, json={"sub_folders": rows})

    @route("GET", "/api/v2/solutions/articles", query=("folder_id",), optional=_PAGED)
    def _articles(self, call: Call) -> Answer:
        folder = call.query["folder_id"]
        rows = [row for row in self.articles if str(row["folder_id"]) == folder]
        # The paging tricks need the folder with more than one page.
        return self._page(call, "articles", rows, main=folder == "20")

    @route("GET", "/api/v2/solutions/articles/{number}")
    def _article_one(self, call: Call, number: str) -> Answer:
        if int(number) in self.broken:
            return self._missing()
        return self._one("article", self.articles, number)

    @route(
        "GET",
        "/api/v2/tickets",
        query=("updated_since",),
        optional=(*_PAGED, "order_type", "filter", "workspace_id"),
    )
    def _tickets(self, call: Call) -> Answer:
        since = datetime.fromisoformat(call.query["updated_since"])
        check(since.tzinfo is not None, "a time without a zone")
        check(call.query.get("order_type") == "asc", "newest first would lose tickets")
        only = call.query.get("filter")
        check(only in (None, "deleted", "spam"), "an unknown filter")
        workspace = call.query.get("workspace_id", "2")
        rows = [
            ticket
            for ticket in self.tickets
            if datetime.fromisoformat(ticket["updated_at"]) > since
            and str(ticket["workspace_id"]) == workspace
            and (ticket[only] if only else not (ticket["deleted"] or ticket["spam"]))
        ]
        return self._page(call, "tickets", sorted(rows, key=lambda row: str(row["created_at"])))

    @route("GET", "/api/v2/tickets/{number}")
    def _ticket_one(self, call: Call, number: str) -> Answer:
        return self._one("ticket", self.tickets, number)

    @route("GET", "/api/v2/tickets/{number}/conversations", optional=(*_PAGED, "order_type"))
    def _talk(self, call: Call, number: str) -> Answer:
        if int(number) not in self.conversations:
            return self._missing()
        check(call.query.get("order_type") == "asc", "the oldest must come first")
        return self._page(call, "conversations", self.conversations[int(number)])

    def _agent(self, number: int) -> dict[str, Any]:
        return {
            "id": number,
            "active": True,
            "email": self.person(_AGENTS[number]),
            "workspace_ids": {1: [2, 3], 2: [2], 3: [3]}[number],
            "member_of": self.member_of[number],
        }

    def _requester(self, number: int) -> dict[str, Any]:
        return {
            "id": number,
            "active": True,
            "is_agent": False,
            "primary_email": self.person(_REQUESTERS[number]),
            "department_ids": self.departments[number],
        }

    @route("GET", "/api/v2/agents", optional=(*_PAGED, "active"))
    def _agent_list(self, call: Call) -> Answer:
        return self._page(call, "agents", [self._agent(number) for number in _AGENTS])

    @route("GET", "/api/v2/agents/{number}")
    def _agent_one(self, call: Call, number: str) -> Answer:
        if int(number) not in _AGENTS:
            return self._missing()
        return Answer(200, json={"agent": self._agent(int(number))})

    @route("GET", "/api/v2/requesters", optional=(*_PAGED, "active"))
    def _requester_list(self, call: Call) -> Answer:
        rows = [self._requester(number) for number in _REQUESTERS]
        return self._page(call, "requesters", rows)

    @route("GET", "/api/v2/requesters/{number}")
    def _requester_one(self, call: Call, number: str) -> Answer:
        if int(number) not in _REQUESTERS:
            return self._missing()
        return Answer(200, json={"requester": self._requester(int(number))})

    @route("GET", "/api/v2/requester_groups/{number}/members", optional=_PAGED)
    def _members(self, call: Call, number: str) -> Answer:
        if int(number) not in self.group_members:
            return self._missing()
        rows = [
            {"id": value, "email": self.person(_REQUESTERS[value])}
            for value in self.group_members[int(number)]
        ]
        return self._page(call, "requesters", rows)


SIMULATION = Freshservice
