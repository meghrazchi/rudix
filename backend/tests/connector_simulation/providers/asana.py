"""An Asana organization: a team project, a public project, and one that is not chosen."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developers.asana.com"
_API = "/api/1.0"
_FILES = "asana-user-private-us-east-1.s3.us-east-1.amazonaws.com"
_LIST = ("limit", "offset", "opt_fields")
_SCOPES = (
    "attachments:read",
    "custom_fields:read",
    "projects:read",
    "stories:read",
    "tasks:read",
    "team_memberships:read",
    "teams:read",
    "users:read",
    "workspaces:read",
)
_SPACE, _TEAM = "1100", "1200"
_CLOSED, _OPEN, _OTHER = "1301", "1302", "1303"


def _shown(value: Any, fields: list[list[str]]) -> Any:
    """What ``opt_fields`` leaves of an object: the id and the named fields, also nested ones."""
    if isinstance(value, list):
        return [_shown(entry, fields) for entry in value]
    if not isinstance(value, dict):
        return value
    shown = {"gid": value["gid"]} if "gid" in value else {}
    for name in {field[0] for field in fields}:
        check(name in value, f"the field {name} is not documented here")
        inner = [field[1:] for field in fields if field[0] == name and field[1:]]
        shown[name] = _shown(value[name], inner)
    return shown


class Asana(Service):
    key = "asana"
    docs = (
        "https://github.com/Asana/openapi/blob/master/defs/asana_oas.yaml",
        f"{_DOCS}/docs/pagination",
        f"{_DOCS}/docs/rate-limits",
        f"{_DOCS}/docs/errors",
        f"{_DOCS}/docs/oauth-scopes",
    )
    sign_in = SignIn(
        docs=(f"{_DOCS}/docs/oauth",),
        authorize_url="https://app.asana.com/-/oauth_authorize",
        token_url="https://app.asana.com/-/oauth_token",
        scopes=_SCOPES,
        pkce=True,
        omits_refresh=True,
        # Asana refuses the access token here and needs only the refresh token.
        revoke=Revoke("POST", "https://app.asana.com/-/oauth_revoke", "form"),
        answer=lambda: {"data": {"id": 1401, "gid": "1401", "name": "Olga"}},
    )
    api_hosts = frozenset({"app.asana.com"})
    file_hosts = frozenset({_FILES})
    settings = {"projects": [_CLOSED, _OPEN]}
    # Projects, two of the team's tasks, one of the public ones, and the end.
    pages = 5
    main_route = "tasks"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        # No list names a deleted task.
        "delete": Arrives.full,
        "access_lost": Arrives.next,
    }

    def seed(self) -> None:
        self.count = 2000
        self.tasks: dict[str, dict[str, Any]] = {}
        # Asana also counts a new project as a change of the task, but not in ``modified_at``.
        self.touched: dict[str, datetime] = {}
        self.stories: dict[str, list[dict[str, Any]]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.contents: dict[str, bytes] = {}
        self.users = {
            gid: {"gid": gid, "name": self.own(name), "email": self.person(name.lower())}
            for gid, name in (("1401", "Olga"), ("1402", "Vera"), ("1403", "Tim"), ("1404", "Lea"))
        }
        # An address of another domain makes a guest at Asana.
        self.users["1405"] = {
            "gid": "1405",
            "name": self.own("Gina"),
            "email": "gina@guests.example.test",
        }
        self.members = ["1401", "1402"]
        self.projects = {
            _CLOSED: self._project(_CLOSED, "Launch", "private_to_team"),
            _OPEN: self._project(_OPEN, "Handbook", "public_to_workspace"),
            _OTHER: self._project(_OTHER, "Salaries", "private"),
        }
        self._expect_projects()
        self.first = self._task("Printer", self.own("It smokes"), [_CLOSED])
        self._say(self.first, "comment_added", self.own("I bring water"))
        self._say(self.first, "assigned", self.own("assigned to Vera"))
        self._attach(self.first, "Plan.txt", self.own("the plan").encode())
        self.second = self._task("Door", self.own("It squeaks"), [_CLOSED, _OTHER])
        self._task("Window", self.own("It is open"), [_CLOSED, _OPEN])
        self._expect(self.first, "Printer", "It smokes", "I bring water", "High")

    # -- data ------------------------------------------------------------------------

    def _project(self, gid: str, name: str, privacy: str) -> dict[str, Any]:
        now = millis(self.early())
        return {
            "gid": gid,
            "name": name,
            "notes": self.own(f"About {name}"),
            "archived": False,
            "created_at": now,
            "modified_at": now,
            "start_on": None,
            "due_on": "2027-03-01",
            "owner": self.users["1401"],
            "permalink_url": f"https://app.asana.com/1/{_SPACE}/project/{gid}",
            "privacy_setting": privacy,
            "team": {"gid": _TEAM, "name": "Makers"},
            "workspace": {"gid": _SPACE, "name": "A"},
            "current_status": {
                "gid": f"9{gid}",
                "title": "On track",
                "text": self.own(f"{name} goes well"),
                "author": self.users["1402"],
                "created_at": now,
            },
        }

    @property
    def _closed_readers(self) -> frozenset[str]:
        # The team: Tim. Lea has limited access and is no reader.
        return frozenset(self.users[gid]["email"] for gid in [*self.members, "1403"])

    @property
    def _open_readers(self) -> frozenset[str]:
        """Everybody of the organization, without its guest."""
        return frozenset(user["email"] for gid, user in self.users.items() if gid != "1405")

    def _readers(self, projects: list[str]) -> frozenset[str]:
        if _OPEN in projects:
            return self._open_readers
        return self._closed_readers if _CLOSED in projects else frozenset()

    def _expect_projects(self) -> None:
        for gid in (_CLOSED, _OPEN):
            name = self.projects[gid]["name"]
            texts = (self.own(f"About {name}"), self.own(f"{name} goes well"))
            self.expected[f"project:{gid}"] = Expect(name, self._readers([gid]), texts)

    def _expect(self, gid: str, title: str, *texts: str) -> None:
        readers = self._readers([entry["gid"] for entry in self.tasks[gid]["projects"]])
        self.expected[f"task:{gid}"] = Expect(title, readers, texts)

    def _time(self) -> datetime:
        return self.tick() if hasattr(self, "second") else self.early()

    def _gid(self) -> str:
        self.count += 1
        return str(self.count)

    def _task(self, title: str, notes: str, projects: list[str]) -> str:
        gid, now = self._gid(), self._time()
        field = {"gid": "1501", "name": "Priority", "display_value": "High"}
        secret = {"gid": "1502", "name": "Budget", "display_value": "a million"}
        self.tasks[gid] = {
            "gid": gid,
            "name": title,
            "notes": notes,
            "resource_subtype": "default_task",
            "completed": False,
            "created_at": millis(now),
            "modified_at": millis(now),
            "start_on": None,
            "due_on": "2027-01-15",
            "due_at": None,
            "assignee": self.users["1402"],
            "permalink_url": f"https://app.asana.com/1/{_SPACE}/project/{projects[0]}/task/{gid}",
            "custom_fields": [
                {**field, "privacy_setting": "public_with_guests"},
                {**secret, "privacy_setting": "private"},
            ],
            "projects": [{"gid": entry} for entry in projects],
        }
        self.touched[gid] = now
        self._expect(gid, title, notes)
        return gid

    def _say(self, task: str, subtype: str, text: str) -> None:
        entry = {"gid": self._gid(), "created_at": millis(self._time()), "text": text}
        entry |= {"resource_subtype": subtype, "created_by": self.users["1403"]}
        self.stories.setdefault(task, []).append(entry)

    def _attach(self, parent: str, name: str, content: bytes, **changes: Any) -> str:
        gid = self._gid()
        address = f"https://{_FILES}/assets/{gid}/file?X-Amz-Signature=sig.{self.name}.end"
        self.contents[gid] = content
        self.files[gid] = {
            "gid": gid,
            "name": name,
            "resource_subtype": "asana",
            "size": len(content),
            "created_at": millis(self._time()),
            "download_url": address,
            "parent": {"gid": parent},
            **changes,
        }
        readers = self.expected[f"task:{parent}"].readers
        self.expected[f"attachment:{gid}"] = Expect(name, readers, content=content)
        return f"attachment:{gid}"

    def _change(self, gid: str, **changes: Any) -> None:
        now = self._time()
        self.tasks[gid].update(changes, modified_at=millis(now))
        self.touched[gid] = now

    def add_item(self, title: str, text: str) -> str:
        return f"task:{self._task(title, text, [_CLOSED])}"

    def edit(self) -> None:
        self._change(self.first, notes=self.own("It is on fire"), completed=True)
        self._say(self.first, "comment_added", self.own("Run"))
        texts = (self.own("It is on fire"), self.own("Run"), "Status: Completed")
        self._expect(self.first, "Printer", *texts)
        self.projects[_CLOSED]["current_status"]["text"] = self.own("Launch is late")
        want = self.expected[f"project:{_CLOSED}"]
        texts = (self.own("Launch is late"),)
        self.expected[f"project:{_CLOSED}"] = Expect(want.title, want.readers, texts)

    def open_up(self) -> None:
        self.move()

    def restricts(self) -> str:
        return f"task:{self.first}"

    def restrict(self) -> str:
        """Out of the public project, into the one of the team."""
        secret = self.own("Olga did it")
        self._change(self.first, notes=secret, projects=[{"gid": _CLOSED}])
        for item_id, want in self.expected.items():
            if item_id == f"task:{self.first}":
                self.expected[item_id] = Expect(want.title, self._closed_readers, (secret,))
            elif item_id.startswith("attachment:"):
                self.expected[item_id] = Expect(
                    want.title, self._closed_readers, want.text, want.content
                )
        return secret

    def rename(self) -> None:
        self._change(self.first, name="Printer is gone")
        self._expect(self.first, "Printer is gone", self.own("It smokes"))

    def move(self) -> None:
        """Into the public project: another place, and the organization may read it."""
        self.tasks[self.first]["projects"] = [{"gid": _OPEN}]
        self.touched[self.first] = self._time()
        for item_id, want in self.expected.items():
            if item_id == f"task:{self.first}" or item_id.startswith("attachment:"):
                self.expected[item_id] = Expect(
                    want.title, self._open_readers, want.text, want.content
                )

    def delete(self) -> None:
        del self.tasks[self.first]
        del self.expected[f"task:{self.first}"]
        for gid in [gid for gid, file in self.files.items() if file["parent"]["gid"] == self.first]:
            del self.files[gid], self.expected[f"attachment:{gid}"]

    def access_lost(self) -> None:
        before = self._closed_readers
        self.members.remove("1402")
        for item_id, want in self.expected.items():
            if want.readers == before:
                readers = self._closed_readers
                self.expected[item_id] = Expect(want.title, readers, want.text, want.content)

    def add_sparse(self) -> None:
        gid = self._task("", "", [_CLOSED])
        for name in ("assignee", "due_on", "permalink_url", "notes"):
            self.tasks[gid][name] = None
        self.tasks[gid]["custom_fields"] = []
        self._expect(gid, "Untitled task", "Status: Open")

    def add_odd(self) -> None:
        for name, changes in (
            ("Huge.pdf", {"size": 900_000_000}),
            ("Empty.txt", {"size": 0}),
            ("Photo.png", {}),
            ("Shared.pdf", {"resource_subtype": "gdrive"}),
        ):
            del self.expected[self._attach(self.second, name, b"x", **changes)]
        item_id = self._attach(self.second, "Broken.txt", b"x", download_url=None)
        self.expected[item_id] = Expect("Broken.txt", self._closed_readers)
        section = self._task("Next week:", "", [_CLOSED])
        self.tasks[section]["resource_subtype"] = "section"
        del self.expected[f"task:{section}"]

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def _error(status: int, message: str, **headers: str) -> Answer:
        return Answer(status, headers=headers, json={"errors": [{"message": message}]})

    def rate_limited(self, seconds: int) -> Answer:
        headers = {"Retry-After": str(seconds)}
        return self._error(429, "You have made too many requests recently.", **headers)

    def unauthorized(self) -> Answer:
        return self._error(401, "Not Authorized")

    @staticmethod
    def _fields(call: Call) -> list[list[str]]:
        return [name.split(".") for name in call.query["opt_fields"].split(",")]

    def _one(self, call: Call, found: dict[str, Any] | None) -> Answer:
        if found is None:
            return self._error(404, "Unknown object")
        return Answer(200, json={"data": _shown(found, self._fields(call))})

    def _many(self, call: Call, rows: list[Any], *, main: bool = False) -> Answer:
        limit = int(call.query["limit"])
        check(1 <= limit <= 100, "limit must be between 1 and 100")
        token = call.query.get("offset")
        # Asana's token belongs to the same request.
        same = {k: v for k, v in call.query.items() if k != "offset"}
        listing = f"{call.path}?{sorted(same.items())}"
        shown, following = self.paging.cut(listing, rows, limit=limit, token=token, main=main)
        page = None
        if following:
            path = f"{call.path}?offset={following}"
            page = {"offset": following, "path": path, "uri": f"https://app.asana.com{path}"}
        data = _shown(shown, self._fields(call))
        return Answer(200, json={"data": data, "next_page": page})

    @route("GET", f"{_API}/workspaces", optional=_LIST)
    def _workspaces(self, call: Call) -> Answer:
        return self._many(call, [{"gid": "1099", "name": "Personal"}, {"gid": _SPACE, "name": "A"}])

    @route("GET", f"{_API}/workspaces/{{gid}}", optional=("opt_fields",))
    def _workspace(self, call: Call, gid: str) -> Answer:
        check(gid == _SPACE, "an unknown workspace")
        domain = self.person("x").partition("@")[2]
        return self._one(call, {"gid": gid, "is_organization": True, "email_domains": [domain]})

    @route("GET", f"{_API}/users", query=("workspace",), optional=_LIST)
    def _people(self, call: Call) -> Answer:
        """Guests are in this list, and nothing in it marks them."""
        check(call.query["workspace"] == _SPACE, "an unknown workspace")
        return self._many(call, list(self.users.values()))

    @route("GET", f"{_API}/projects", query=("workspace",), optional=(*_LIST, "archived"))
    def _projects(self, call: Call) -> Answer:
        check(call.query["workspace"] in {"1099", _SPACE}, "an unknown workspace")
        rows = list(self.projects.values()) if call.query["workspace"] == _SPACE else []
        return self._many(call, rows)

    @route("GET", f"{_API}/projects/{{gid}}", optional=("opt_fields",))
    def _one_project(self, call: Call, gid: str) -> Answer:
        members = [self.users[entry] for entry in self.members] if gid == _CLOSED else []
        return self._one(call, {**self.projects[gid], "members": members})

    @route("GET", f"{_API}/teams/{{gid}}/team_memberships", optional=_LIST)
    def _team(self, call: Call, gid: str) -> Answer:
        rows = [
            {"gid": f"16{user}", "user": self.users[user], "is_limited_access": user == "1404"}
            for user in ("1403", "1404")
        ]
        return self._many(call, rows)

    @route("GET", f"{_API}/tasks", query=("project",), optional=(*_LIST, "modified_since"))
    def _tasks(self, call: Call) -> Answer:
        since = call.query.get("modified_since")
        rows = [
            task
            for gid, task in self.tasks.items()
            if {"gid": call.query["project"]} in task["projects"]
            and (since is None or self.touched[gid] >= datetime.fromisoformat(since))
        ]
        return self._many(call, rows, main=True)

    @route("GET", f"{_API}/tasks/{{gid}}", optional=("opt_fields",))
    def _one_task(self, call: Call, gid: str) -> Answer:
        return self._one(call, self.tasks.get(gid))

    @route(
        "GET",
        f"{_API}/tasks/{{gid}}/stories",
        optional=(*_LIST, "resource_subtype", "sort_ascending", "created_after"),
    )
    def _stories(self, call: Call, gid: str) -> Answer:
        subtype = call.query.get("resource_subtype")
        check(subtype in {None, "comment_added"}, "only comment_added is supported")
        rows = [e for e in self.stories.get(gid, []) if subtype in {None, e["resource_subtype"]}]
        if call.query.get("sort_ascending") == "false":
            rows.reverse()
        return self._many(call, rows)

    @route("GET", f"{_API}/attachments", query=("parent",), optional=_LIST)
    def _attachments(self, call: Call) -> Answer:
        parent = call.query["parent"]
        return self._many(call, [f for f in self.files.values() if f["parent"]["gid"] == parent])

    @route("GET", f"{_API}/attachments/{{gid}}", optional=("opt_fields",))
    def _one_attachment(self, call: Call, gid: str) -> Answer:
        return self._one(call, self.files.get(gid))

    @route("GET", "/assets/{gid}/file", query=("X-Amz-Signature",), host=_FILES)
    def _file(self, call: Call, gid: str) -> Answer:
        return Answer(200, content=self.contents[gid])


SIMULATION = Asana
