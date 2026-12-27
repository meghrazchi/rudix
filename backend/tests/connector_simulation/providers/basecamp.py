"""One Basecamp account with a project that has a message board, to-dos, and Docs & Files."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://github.com/basecamp/bc3-api/blob/master"
_API = "3.basecampapi.com"
_LOGIN = "launchpad.37signals.com"
_STORAGE = "storage.3.basecamp.com"
_PROJECT = 2085958504
_PATHS = {"Message": "messages", "Document": "documents", "Todo": "todos", "Upload": "uploads"}
_PREFIXES = {"Message": "message", "Document": "document", "Todo": "todo", "Upload": "upload"}
_PARENTS = {
    "Message": ("Message::Board", "Message Board"),
    "Document": ("Vault", "Docs & Files"),
    "Upload": ("Vault", "Docs & Files"),
    "Todo": ("Todolist", "Launch"),
}
# Two team members, a client, and an agent.
_TEAM = (101, 102)
_CLIENT = 103


class Basecamp(Service):
    key = "basecamp"
    docs = (
        f"{_DOCS}/README.md",
        f"{_DOCS}/sections/projects.md",
        f"{_DOCS}/sections/people.md",
        f"{_DOCS}/sections/recordings.md",
        f"{_DOCS}/sections/messages.md",
        f"{_DOCS}/sections/documents.md",
        f"{_DOCS}/sections/todos.md",
        f"{_DOCS}/sections/uploads.md",
        f"{_DOCS}/sections/comments.md",
    )
    sign_in = SignIn(
        docs=(f"{_DOCS}/sections/authentication.md",),
        authorize_url=f"https://{_LOGIN}/authorization/new",
        token_url=f"https://{_LOGIN}/authorization/token",
        scopes=(),
        expires_in=1_209_600,
    )
    api_hosts = frozenset({_API, _LOGIN})
    file_hosts = frozenset({_STORAGE})
    pages = 5
    main_route = "recordings"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        # Basecamp names no removed items: the run after a delta reads everything.
        "move": Arrives.second,
        "delete": Arrives.second,
        "access_lost": Arrives.next,
    }

    def seed(self) -> None:
        self.account = 190000000 + sum(map(ord, self.name))
        self.paging.cap = 2
        self.settings = {"projects": [f"{self.account}/{_PROJECT}"]}
        self.items: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[dict[str, Any]]] = {}
        self.files: dict[int, bytes] = {}
        self.people = {101: ("User", False), 102: ("User", False), _CLIENT: ("User", True)}
        self.people[104] = ("Agent", False)
        self.last = 1000
        self.started = False
        self.plan = self._make("Message", "Plan", self.own("Ship it"), clients=True)
        self._say(self.plan, self.own("Looks good"))
        self._make("Message", "Lunch", self.own("On Friday"))
        self._make("Message", "Desks", self.own("Arrive soon"))
        self.guide = self._make("Document", "Guide", self.own("Read this first"))
        self.task = self._make("Todo", "Fix printer", self.own("It smokes"))
        self._say(self.task, self.own("Ordered a part"))
        self.sheet = self._file("rules.txt", self.own("No smoking").encode())
        self.old = self._make("Document", "Old rules", self.own("Be quiet"))
        self.started = True

    # -- data ------------------------------------------------------------------------

    def _time(self) -> str:
        return millis(self.tick() if self.started else self.early())

    def _key(self, number: int) -> str:
        return f"{_PREFIXES[self.items[number]['type']]}:{self.account}:{_PROJECT}:{number}"

    def _make(self, kind: str, title: str, text: str, *, clients: bool = False) -> int:
        self.last += 1
        number, now = self.last, self._time()
        parent_type, parent_title = _PARENTS[kind]
        row: dict[str, Any] = {
            "id": number,
            "status": "active",
            "type": kind,
            "title": title,
            "visible_to_clients": clients,
            "created_at": now,
            "updated_at": now,
            "comments_count": 0,
            "bucket": {"id": _PROJECT, "name": "Laptop", "type": "Project"},
            "parent": {"id": 5, "type": parent_type, "title": parent_title},
            "creator": {"id": 101, "name": "Person 101"},
            "app_url": f"https://3.basecamp.com/{self.account}/buckets/{_PROJECT}/x/{number}",
        }
        if kind == "Todo":
            row.update(content=title, description=text, completed=False, due_on=None, assignees=[])
        elif kind != "Upload":
            row["content"] = f"<div>{text}</div>"
        self.items[number] = row
        if kind != "Upload":
            self._expect(number, text)
        return number

    def _file(self, name: str, content: bytes) -> int:
        number = self._make("Upload", name, "")
        self.files[number] = content
        self.items[number].update(
            filename=name,
            byte_size=len(content),
            content_type="text/plain",
            download_url=f"https://{_API}/{self.account}/buckets/{_PROJECT}"
            f"/uploads/{number}/download/{name}",
        )
        if name.endswith((".txt", ".pdf")) and len(content) < 10_000_000:
            self.expected[self._key(number)] = Expect(name, self._readers(number), content=content)
        return number

    def _readers(self, number: int) -> frozenset[str]:
        parts = [self.items[number], *self.comments.get(number, [])]
        shown = all(part.get("visible_to_clients") is True for part in parts)
        return frozenset(
            str(person)
            for person, (kind, client) in self.people.items()
            if kind == "User" and (shown or not client)
        )

    def _expect(self, number: int, *text: str) -> None:
        row = self.items[number]
        self.expected[self._key(number)] = Expect(
            row.get("title") or "Untitled", self._readers(number), text
        )

    def _say(self, number: int, text: str) -> None:
        self.last += 1
        now, row = self._time(), self.items[number]
        self.comments.setdefault(number, []).append(
            {
                "id": self.last,
                "status": "active",
                "type": "Comment",
                "visible_to_clients": row["visible_to_clients"],
                "created_at": now,
                "updated_at": now,
                "content": f"<div>{text}</div>",
                "creator": {"id": 102, "name": "Person 102"},
            }
        )
        row["comments_count"] += 1
        self._expect(number, *self.expected[self._key(number)].text, text)

    def _change(self, number: int, text: str, **changes: Any) -> None:
        field = "description" if self.items[number]["type"] == "Todo" else "content"
        self.items[number].update({field: f"<div>{text}</div>", "updated_at": self._time()})
        self.items[number].update(changes)
        self._expect(number, text)

    def add_item(self, title: str, text: str) -> str:
        return self._key(self._make("Message", title, text))

    def edit(self) -> None:
        self._change(self.plan, self.own("Ship it tomorrow"))
        self._change(self.task, self.own("It is on fire"))

    def rename(self) -> None:
        self.items[self.guide].update(title="Handbook", updated_at=self._time())
        self._expect(self.guide, self.own("Read this first"))

    def _remove(self, number: int) -> None:
        self.expected.pop(self._key(number))
        del self.items[number]

    def move(self) -> None:
        """A move gives the recording a new id."""
        self._remove(self.old)
        self._make("Document", "Old rules", self.own("Be quiet"))

    def delete(self) -> None:
        self.expected.pop(self._key(self.guide))
        self.items[self.guide]["status"] = "trashed"

    def access_lost(self) -> None:
        del self.people[102]
        for key, want in list(self.expected.items()):
            readers = self._readers(int(key.rsplit(":", 1)[1]))
            self.expected[key] = Expect(want.title, readers, want.text, want.content)

    def open_up(self) -> None:
        self.items[self.plan]["visible_to_clients"] = True

    def restricts(self) -> str:
        return self._key(self.plan)

    def restrict(self) -> str:
        secret = self.own("Olga did it")
        self.items[self.plan]["visible_to_clients"] = False
        for comment in self.comments[self.plan]:
            comment["visible_to_clients"] = False
        self._change(self.plan, secret)
        return secret

    def add_sparse(self) -> None:
        number = self._make("Message", "", "")
        row = self.items[number]
        for name in ("title", "content", "visible_to_clients", "updated_at", "app_url"):
            del row[name]
        del row["creator"], row["comments_count"]
        self._expect(number, "Untitled")

    def add_odd(self) -> None:
        """Drafts, archived items, and files that are too large or of another type."""
        for status in ("drafted", "archived"):
            number = self._make("Message", "Hidden", self.own("Not for anybody"))
            self.items[number]["status"] = status
            del self.expected[self._key(number)]
        self._file("movie.mp4", b"a film")
        self._file("huge.txt", b"x" * 11_000_000)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(429, headers={"Retry-After": str(seconds)}, text="Too Many Requests")

    def unauthorized(self) -> Answer:
        return Answer(401, json={"error": "OAuth token expired"})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        agent = call.headers.get("user-agent", "")
        contact = "(http" in agent or "@" in agent
        check(contact, "the User-Agent names the app and a link or an address")

    def _ours(self, account: str) -> None:
        check(account == str(self.account), "another account")

    def _list(self, call: Call, listing: str, rows: list[Any], *, main: bool = False) -> Answer:
        shown, token = self.paging.cut(
            listing, rows, limit=100, token=call.query.get("page"), main=main
        )
        headers = {"X-Total-Count": str(len(rows))}
        if token:
            query = urlencode({**call.query, "page": token})
            headers["Link"] = f'<https://{_API}{call.path}?{query}>; rel="next"'
        return Answer(200, json=shown, headers=headers)

    @route("GET", "/authorization.json", host=_LOGIN)
    def _authorization(self, call: Call) -> Answer:
        account = {
            "product": "bc3",
            "id": self.account,
            "name": "Acme",
            "href": f"https://{_API}/{self.account}",
        }
        other = {"product": "bcx", "id": 1, "name": "Classic"}
        return Answer(200, json={"identity": {"id": 9}, "accounts": [account, other]})

    @route("GET", "/{account}/projects.json", optional=("page", "status"), host=_API)
    def _projects(self, call: Call, account: str) -> Answer:
        self._ours(account)
        dock = [
            {"id": number, "name": name, "enabled": name != "chat"}
            for number, name in enumerate(("message_board", "todoset", "vault", "chat"))
        ]
        row = {"id": _PROJECT, "status": "active", "name": "Laptop", "dock": dock}
        return self._list(call, "projects", [row])

    def _person(self, number: int) -> dict[str, Any]:
        kind, client = self.people[number]
        return {
            "id": number,
            "name": f"Person {number}",
            "personable_type": kind,
            "client": client,
            "email_address": "p@redacted.invalid",
        }

    @route("GET", "/{account}/projects/{project}/people.json", optional=("page",), host=_API)
    def _on_project(self, call: Call, account: str, project: str) -> Answer:
        self._ours(account)
        check(project == str(_PROJECT), "a project that is not joined")
        return self._list(call, "people", [self._person(number) for number in self.people])

    @route(
        "GET",
        "/{account}/projects/recordings.json",
        query=("type",),
        optional=("bucket", "status", "sort", "direction", "page"),
        host=_API,
    )
    def _recordings(self, call: Call, account: str) -> Answer:
        self._ours(account)
        kind = call.query["type"]
        check(kind in _PATHS, f"an unknown type {kind}")
        check(call.query.get("bucket") == str(_PROJECT), "a project that is not joined")
        check(call.query.get("sort", "created_at") in ("created_at", "updated_at"), "sort")
        check(call.query.get("direction", "desc") in ("asc", "desc"), "direction")
        status = call.query.get("status", "active")
        rows = [
            row
            for row in self.items.values()
            if row["type"] == kind and row["status"] in (status, "drafted")
        ]
        return self._list(call, f"recordings {kind}", rows, main=True)

    def _item(self, account: str, project: str, kind: str, number: str) -> Answer:
        """The project-scoped form. By number alone, reading could join another project."""
        self._ours(account)
        check(project == str(_PROJECT), "a project that is not joined")
        row = self.items.get(int(number))
        if row is None or row["type"] != kind:
            return Answer(404, json={})
        return Answer(200, json=row)

    @route("GET", "/{account}/buckets/{project}/messages/{number}.json", host=_API)
    def _message(self, call: Call, account: str, project: str, number: str) -> Answer:
        return self._item(account, project, "Message", number)

    @route("GET", "/{account}/buckets/{project}/documents/{number}.json", host=_API)
    def _document(self, call: Call, account: str, project: str, number: str) -> Answer:
        return self._item(account, project, "Document", number)

    @route("GET", "/{account}/buckets/{project}/todos/{number}.json", host=_API)
    def _todo(self, call: Call, account: str, project: str, number: str) -> Answer:
        return self._item(account, project, "Todo", number)

    @route("GET", "/{account}/buckets/{project}/uploads/{number}.json", host=_API)
    def _upload(self, call: Call, account: str, project: str, number: str) -> Answer:
        return self._item(account, project, "Upload", number)

    @route(
        "GET",
        "/{account}/buckets/{project}/recordings/{number}/comments.json",
        optional=("page",),
        host=_API,
    )
    def _said(self, call: Call, account: str, project: str, number: str) -> Answer:
        self._ours(account)
        check(project == str(_PROJECT), "a project that is not joined")
        return self._list(call, f"comments {number}", self.comments.get(int(number), []))

    @route("GET", "/{account}/my/profile.json", host=_API)
    def _me(self, call: Call, account: str) -> Answer:
        if account != str(self.account):
            return Answer(404, json={})
        return Answer(200, json=self._person(101))

    @route("GET", "/{account}/buckets/{project}/uploads/{number}/download/{name}", host=_API)
    def _download(self, call: Call, account: str, project: str, number: str, name: str) -> Answer:
        self._ours(account)
        location = f"https://{_STORAGE}/signed/file.{self.name}.{number}"
        return Answer(302, headers={"Location": location})

    @route("GET", "/signed/{file}", host=_STORAGE)
    def _stored(self, call: Call, file: str) -> Answer:
        check("authorization" not in call.headers, "the file address takes no token")
        return Answer(200, content=self.files[int(file.rsplit(".", 1)[1])])


SIMULATION = Basecamp
