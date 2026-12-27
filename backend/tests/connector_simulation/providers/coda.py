"""A Coda workspace with folders, docs, pages, and tables, read with one person's API token.

Written from the API reference (OpenAPI 1.7.0): tokens restricted to reading may only GET.
"""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://docs.superhuman.com/developers/apis/v1"
_HOST = "docs.superhuman.com"
_BASE = "/apis/v1"
_LIST = ("limit", "pageToken")
_PEOPLE = ("vera", "olga", "gino")


class ApiToken(SignInServer):
    """A token from the account settings: no browser, no refresh."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def renew(self) -> None:
        self.generation += 1
        self.access = f"simulated-placeholder-{self.tag}-{self.generation}-end"

    def end_access(self) -> None:
        self.access = "revoked"

    def secrets(self) -> list[str]:
        return [
            f"simulated-placeholder-{self.tag}-{number}-end"
            for number in range(1, self.generation + 1)
        ]


class Coda(Service):
    key = "coda"
    docs = (_API, "https://docs.superhuman.com/apis/v1/openapi.json")
    api_hosts = frozenset({_HOST})
    pages = 5
    main_route = "rows"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.second,
        "delete": Arrives.second,
        "access_lost": Arrives.next,
    }
    unsupported = {"refresh": "an API token has no refresh"}

    def __init__(self, name: str) -> None:
        self.sign_in = SignIn(
            docs=(_API,),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: ApiToken = ApiToken(name, self.sign_in)
        self.sign_in.keeps["api_token"] = self.auth.access

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {"api_token": wrong or self.auth.access}

    def knows(self, call: Call) -> bool:
        return f"-{self.name}-" in call.everything()

    def answer(self, call: Call) -> Answer:
        """Everything below a doc that is gone is gone too."""
        parts = call.path.removeprefix(f"{_BASE}/").split("/")
        if len(parts) > 2 and parts[0] == "docs" and parts[1] not in self.docs_:
            return self._missing() if self.is_signed_in(call) else self.unauthorized()
        return super().answer(call)

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(429, headers={"retry-after": str(seconds)}, json={"statusCode": 429})

    # -- the account ---------------------------------------------------------------

    def seed(self) -> None:
        self.workspace = f"ws-{self.name}"
        self.folder = f"fl-{self.name}"
        self.members = [self.person(who) for who in _PEOPLE] + ["ext@partner.example.test"]
        self.docs_: dict[str, dict[str, Any]] = {}
        self.broken: set[str] = set()
        self.plan = f"D-plan-{self.name}"
        self.team = f"D-team-{self.name}"
        self._doc(
            self.plan,
            "Plan",
            "fl-elsewhere",
            [self._email("olga", "readonly"), {"type": "anyone"}, self._email("gino", "none")],
        )
        self._doc(self.team, "Team", self.folder, [self._domain(), self._group()])
        self.settings = {"sources": [f"doc:{self.plan}", f"folder:{self.folder}"]}
        self.intro = self._page(self.plan, "Intro", "Welcome to the plan")
        self.goals = self._page(self.plan, "Goals", "Ship in spring")
        self.notes = self._page(self.team, "Notes", "Weekly meeting")
        self._table(self.plan, "grid-tasks", "Tasks")
        self.task = self._row(self.plan, "grid-tasks", "Buy paint", "open")
        self.other = self._row(self.plan, "grid-tasks", "Book room", "done")
        self._row(self.plan, "grid-tasks", "Call printer", "open")

    @staticmethod
    def _grant(principal: dict[str, Any], access: str = "readonly") -> dict[str, Any]:
        return {"principal": principal, "access": access}

    def _email(self, who: str, access: str = "write") -> dict[str, Any]:
        return {"type": "email", "email": self.person(who), "_access": access}

    def _domain(self) -> dict[str, Any]:
        return {"type": "domain", "domain": f"{self.name}.example.test"}

    def _group(self) -> dict[str, Any]:
        return {"type": "group", "groupId": "grp-sales", "groupName": "Sales"}

    def _doc(self, doc_id: str, name: str, folder: str, principals: list[dict[str, Any]]) -> None:
        self.docs_[doc_id] = {
            "name": self.own(name),
            "folder": folder,
            "owner": self.person("vera"),
            "permissions": [
                {
                    "id": f"perm-{number}",
                    "access": entry.pop("_access", "readonly"),
                    "principal": entry,
                }
                for number, entry in enumerate(principals)
            ],
            "pages": [],
            "tables": {},
        }

    def _readers(self, doc_id: str) -> frozenset[str]:
        doc = self.docs_[doc_id]
        found = {doc["owner"]}
        denied = set()
        groups = set()
        for entry in doc["permissions"]:
            principal = entry["principal"]
            if entry["access"] == "none":
                denied.add(principal["email"])
            elif principal["type"] == "email":
                found.add(principal["email"])
            elif principal["type"] == "domain":
                groups |= {m for m in self.members if m.endswith("@" + principal["domain"])}
            elif principal["type"] == "workspace":
                groups |= set(self.members)
        # Nothing takes one person out of a group, so a refusal closes the groups.
        return frozenset((found | (set() if denied else groups)) - denied)

    def _when(self) -> str:
        return iso(self.tick() if hasattr(self, "task") else self.early())

    def _expect(self, item_id: str, title: str, *text: str) -> None:
        self.expected[item_id] = Expect(title, self._readers(item_id.split(":")[1]), text)

    def _page(self, doc_id: str, name: str, text: str, *, kind: str = "canvas") -> str:
        pages = self.docs_[doc_id]["pages"]
        page_id = f"canvas-{len(pages)}-{len(self.expected)}"
        title = self.own(name)
        pages.append(
            {
                "id": page_id,
                "type": "page",
                "name": title,
                "subtitle": "",
                "contentType": kind,
                "browserLink": f"https://coda.io/d/_d{doc_id}/_su{page_id}",
                "updatedAt": self._when(),
                "lines": [self.own(text)],
            }
        )
        item_id = f"page:{doc_id}:{page_id}"
        if kind == "canvas":
            self._expect(item_id, title, self.own(text))
        return item_id

    def _table(self, doc_id: str, table_id: str, name: str, *, kind: str = "table") -> None:
        columns = [
            {"id": "c-name", "name": "Name", "format": {"type": "text"}},
            {"id": "c-state", "name": "State", "format": {"type": "select"}},
            {"id": "c-go", "name": "Go", "format": {"type": "button"}},
        ]
        self.docs_[doc_id]["tables"][table_id] = {
            "name": self.own(name),
            "tableType": kind,
            "columns": columns,
            "rows": [],
        }

    def _row(self, doc_id: str, table_id: str, name: str, state: str) -> str:
        rows = self.docs_[doc_id]["tables"][table_id]["rows"]
        row_id = f"i-{table_id}-{len(rows)}"
        title = self.own(name)
        rows.append(
            {
                "id": row_id,
                "type": "row",
                "name": title,
                "browserLink": f"https://coda.io/d/_d{doc_id}#_t{table_id}/_r{row_id}",
                "updatedAt": self._when(),
                "values": {"c-name": title, "c-state": state, "c-go": "Press"},
            }
        )
        item_id = f"row:{doc_id}:{table_id}:{row_id}"
        self._expect(item_id, title, title, state)
        return item_id

    def _find_page(self, item_id: str) -> dict[str, Any]:
        _, doc_id, page_id = item_id.split(":")
        return next(p for p in self.docs_[doc_id]["pages"] if p["id"] == page_id)

    def _find_row(self, item_id: str) -> dict[str, Any]:
        _, doc_id, table_id, row_id = item_id.split(":")
        return next(r for r in self.docs_[doc_id]["tables"][table_id]["rows"] if r["id"] == row_id)

    def add_item(self, title: str, text: str) -> str:
        doc = self.docs_[self.team]
        page_id = f"canvas-new-{len(doc['pages'])}"
        page = {
            "id": page_id,
            "type": "page",
            "name": title,
            "contentType": "canvas",
            "browserLink": f"https://coda.io/d/_d{self.team}/_su{page_id}",
            "updatedAt": self._when(),
            "lines": [text],
        }
        doc["pages"].append(page)
        item_id = f"page:{self.team}:{page_id}"
        self._expect(item_id, title, text)
        return item_id

    def _rewrite(self, item_id: str, text: str) -> None:
        page = self._find_page(item_id)
        page.update(lines=[text], updatedAt=self._when())
        self._expect(item_id, page["name"], text)

    def edit(self) -> None:
        self._rewrite(self.intro, self.own("A new welcome"))
        row = self._find_row(self.task)
        row["values"]["c-state"] = "blocked"
        row["updatedAt"] = self._when()
        self._expect(self.task, row["name"], "blocked")

    def rename(self) -> None:
        title = self.own("Another name")
        self._find_page(self.intro).update(name=title, updatedAt=self._when())
        self._expect(self.intro, title, title)
        row = self._find_row(self.task)
        row.update(name=title, updatedAt=self._when())
        row["values"]["c-name"] = title
        self._expect(self.task, title, title)

    def move(self) -> None:
        """A doc leaves the chosen folder."""
        self.docs_[self.team]["folder"] = "fl-elsewhere"
        for item_id in [i for i in self.expected if i.split(":")[1] == self.team]:
            del self.expected[item_id]

    def delete(self) -> None:
        self.docs_[self.plan]["pages"].remove(self._find_page(self.goals))
        rows = self.docs_[self.plan]["tables"]["grid-tasks"]["rows"]
        rows.remove(self._find_row(self.other))
        del self.expected[self.goals], self.expected[self.other]

    def access_lost(self) -> None:
        doc = self.docs_[self.plan]
        doc["permissions"] = [
            p for p in doc["permissions"] if p["principal"].get("email") != self.person("olga")
        ]
        self.members.remove(self.person("gino"))
        for item_id, want in list(self.expected.items()):
            self._expect(item_id, want.title, *want.text)

    def restricts(self) -> str:
        return self.intro

    def restrict(self) -> str:
        secret = self.own("Secret price")
        doc = self.docs_[self.plan]
        doc["permissions"] = []
        self._rewrite(self.intro, secret)
        for item_id, want in list(self.expected.items()):
            self._expect(item_id, want.title, *want.text)
        return secret

    def add_sparse(self) -> None:
        item_id = self._page(self.team, "Bare", "only text")
        page = self._find_page(item_id)
        for name in ("subtitle", "updatedAt", "browserLink"):
            del page[name]
        self._table(self.team, "grid-bare", "Bare table")
        row = self._row(self.team, "grid-bare", "Bare row", "")
        for name in ("updatedAt", "browserLink"):
            del self._find_row(row)[name]
        self._expect(row, self.own("Bare row"), self.own("Bare row"))

    def add_odd(self) -> None:
        self._page(self.team, "Embed", "not ours", kind="embed")
        self._page(self.team, "Synced", "from another doc", kind="syncPage")
        broken = self._page(self.team, "Broken", "cannot be read")
        self.broken.add(broken.split(":")[2])
        self.expected[broken] = Expect(self.own("Broken"), self._readers(self.team))
        self._table(self.team, "table-view", "A view", kind="view")
        self._table(self.team, "grid-empty", "Empty rows")
        self.docs_[self.team]["tables"]["grid-empty"]["rows"].append(
            {"id": "i-empty", "type": "row", "name": "", "values": {"c-name": ""}}
        )

    # -- the API ---------------------------------------------------------------------

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"statusCode": 404, "statusMessage": "Not Found"})

    def _list(self, call: Call, rows: list[Any], *, main: bool = False) -> Answer:
        limit = int(call.query.get("limit", "100"))
        check(1 <= limit <= 500, "a limit out of range")
        shown, token = self.paging.cut(
            call.path, rows, limit=limit, token=call.query.get("pageToken"), main=main
        )
        body: dict[str, Any] = {"items": shown, "href": f"https://{_HOST}{call.path}"}
        if token:
            body["nextPageToken"] = token
        return Answer(200, json=body)

    def _doc_body(self, doc_id: str) -> dict[str, Any]:
        doc = self.docs_[doc_id]
        return {
            "id": doc_id,
            "type": "doc",
            "name": doc["name"],
            "owner": doc["owner"],
            "workspaceId": self.workspace,
            "folderId": doc["folder"],
            "updatedAt": "2026-01-01T00:00:00Z",
            "browserLink": f"https://coda.io/d/_d{doc_id}",
        }

    def _folder_body(self, folder: str) -> dict[str, Any]:
        return {
            "id": folder,
            "type": "folder",
            "name": self.own("Folder"),
            "workspace": {"id": self.workspace},
            "browserLink": f"https://coda.io/folders/{folder}",
        }

    @route("GET", f"{_BASE}/whoami")
    def _whoami(self, call: Call) -> Answer:
        workspace = {"id": self.workspace, "type": "workspace"}
        return Answer(200, json={"loginId": self.person("vera"), "workspace": workspace})

    @route("GET", f"{_BASE}/folders", optional=(*_LIST, "workspaceId", "isStarred"))
    def _folders(self, call: Call) -> Answer:
        check(call.query.get("workspaceId") == self.workspace, "another workspace")
        return self._list(call, [self._folder_body(self.folder)])

    @route("GET", f"{_BASE}/folders/{{folder}}")
    def _folder_one(self, call: Call, folder: str) -> Answer:
        if folder != self.folder:
            return self._missing()
        return Answer(200, json=self._folder_body(folder))

    @route("GET", f"{_BASE}/folders/{{folder}}/children", optional=_LIST)
    def _children(self, call: Call, folder: str) -> Answer:
        return self._list(call, [])

    @route("GET", f"{_BASE}/docs", optional=(*_LIST, "folderId", "workspaceId"))
    def _docs(self, call: Call) -> Answer:
        folder = call.query.get("folderId")
        rows = [
            self._doc_body(doc_id)
            for doc_id, doc in self.docs_.items()
            if folder is None or doc["folder"] == folder
        ]
        return self._list(call, rows)

    @route("GET", f"{_BASE}/docs/{{doc}}")
    def _doc_one(self, call: Call, doc: str) -> Answer:
        return Answer(200, json=self._doc_body(doc)) if doc in self.docs_ else self._missing()

    @route("GET", f"{_BASE}/docs/{{doc}}/acl/permissions", optional=_LIST)
    def _permissions(self, call: Call, doc: str) -> Answer:
        return self._list(call, self.docs_[doc]["permissions"])

    @staticmethod
    def _page_body(page: dict[str, Any]) -> dict[str, Any]:
        return {name: value for name, value in page.items() if name != "lines"}

    @route("GET", f"{_BASE}/docs/{{doc}}/pages", optional=_LIST)
    def _pages(self, call: Call, doc: str) -> Answer:
        return self._list(call, [self._page_body(p) for p in self.docs_[doc]["pages"]])

    def _one_page(self, doc: str, page: str) -> dict[str, Any] | None:
        return next((p for p in self.docs_[doc]["pages"] if p["id"] == page), None)

    @route("GET", f"{_BASE}/docs/{{doc}}/pages/{{page}}")
    def _page_one(self, call: Call, doc: str, page: str) -> Answer:
        found = self._one_page(doc, page)
        return Answer(200, json=self._page_body(found)) if found else self._missing()

    @route(
        "GET", f"{_BASE}/docs/{{doc}}/pages/{{page}}/content", optional=(*_LIST, "contentFormat")
    )
    def _content(self, call: Call, doc: str, page: str) -> Answer:
        found = self._one_page(doc, page)
        if found is None or page in self.broken:
            return self._missing()
        check(call.query.get("contentFormat", "plainText") == "plainText", "an unknown format")
        lines = [
            {
                "id": f"cl-{number}",
                "type": "line",
                "itemContent": {"style": "paragraph", "format": "plainText", "content": line},
            }
            for number, line in enumerate(found["lines"])
        ]
        return self._list(call, lines)

    @staticmethod
    def _table_body(table_id: str, table: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": table_id,
            "type": "table",
            "name": table["name"],
            "tableType": table["tableType"],
        }

    @route("GET", f"{_BASE}/docs/{{doc}}/tables", optional=(*_LIST, "sortBy", "tableTypes"))
    def _tables(self, call: Call, doc: str) -> Answer:
        tables = self.docs_[doc]["tables"]
        return self._list(call, [self._table_body(i, t) for i, t in tables.items()])

    @route("GET", f"{_BASE}/docs/{{doc}}/tables/{{table}}")
    def _table_one(self, call: Call, doc: str, table: str) -> Answer:
        found = self.docs_[doc]["tables"].get(table)
        return Answer(200, json=self._table_body(table, found)) if found else self._missing()

    @route("GET", f"{_BASE}/docs/{{doc}}/tables/{{table}}/columns", optional=_LIST)
    def _columns(self, call: Call, doc: str, table: str) -> Answer:
        return self._list(call, self.docs_[doc]["tables"][table]["columns"])

    @route("GET", f"{_BASE}/docs/{{doc}}/tables/{{table}}/rows", optional=(*_LIST, "valueFormat"))
    def _rows(self, call: Call, doc: str, table: str) -> Answer:
        check(
            call.query.get("valueFormat", "simple") in ("simple", "simpleWithArrays", "rich")
            or "pageToken" in call.query,
            "an unknown value format",
        )
        rows = self.docs_[doc]["tables"][table]["rows"]
        return self._list(call, rows, main=table == "grid-tasks")

    @route("GET", f"{_BASE}/docs/{{doc}}/tables/{{table}}/rows/{{row}}", optional=("valueFormat",))
    def _row_one(self, call: Call, doc: str, table: str, row: str) -> Answer:
        rows = self.docs_[doc]["tables"][table]["rows"]
        found = next((r for r in rows if r["id"] == row), None)
        return Answer(200, json=found) if found else self._missing()

    @route(
        "GET", f"{_BASE}/workspaces/{{workspace}}/users", optional=("pageToken", "includedRoles")
    )
    def _users(self, call: Call, workspace: str) -> Answer:
        check(workspace == self.workspace, "another workspace")
        users = [{"email": m, "name": m, "role": "Editor"} for m in self.members]
        return self._list(call, users)


SIMULATION = Coda
