"""A Wrike account: a private space with a project and a folder, and a space that is not chosen.

Written from the API v4 reference. The full folder entry (``sharedIds``, ``parentIds``) is not in
its current schema; it follows the model the reference describes for tasks and its field lists.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developers.wrike.com"
_API = "/api/v4"
_HOST = "www.wrike.com"
_ACCOUNT = "IEAAAAAA"
_SPACE, _OTHER_SPACE = "IEAAAAAAI4SPACE1", "IEAAAAAAI4SPACE2"
_LAUNCH, _NOTES, _PAY = "IEAAAAAAI4LAUNCH", "IEAAAAAAI4NOTES1", "IEAAAAAAI4PAYPLN"
_ROOT = "IEAAAAAAI7777777"
_MAKERS, _NIGHT = "KUGROUP1", "KUGROUP2"
_OLGA, _VERA, _TIM, _EVE, _LEA, _DAN = (f"KUAAAAA{n}" for n in range(1, 7))
_NO_TIME = "Wrike documents no wait time with a limit, so the connector waits a minute"


def _range(call: Call, name: str) -> tuple[datetime | None, datetime | None]:
    wanted = json.loads(call.query[name])
    check(set(wanted) <= {"start", "end"}, "a date range has start and end")
    found = []
    for key in ("start", "end"):
        value = wanted.get(key)
        check(value is None or value.endswith("Z"), "a date is written as yyyy-MM-ddTHH:mm:ssZ")
        found.append(None if value is None else datetime.fromisoformat(value))
    return found[0], found[1]


def _within(value: str, start: datetime | None, end: datetime | None) -> bool:
    moment = datetime.fromisoformat(value)
    return (start is None or moment >= start) and (end is None or moment <= end)


def _fields(call: Call, known: set[str]) -> None:
    if "fields" in call.query:
        check(set(json.loads(call.query["fields"])) <= known, "an unknown optional field")


class Wrike(Service):
    key = "wrike"
    docs = (
        f"{_DOCS}/docs/oauth-20-authorization",
        f"{_DOCS}/reference/gettasksempty",
        f"{_DOCS}/reference/getfolderssingletasks",
        f"{_DOCS}/reference/getfoldersmulti",
        f"{_DOCS}/reference/getspacesempty",
        f"{_DOCS}/reference/getgroupssingle",
        f"{_DOCS}/reference/getcontactsempty",
        f"{_DOCS}/reference/getcommentsempty",
        f"{_DOCS}/reference/getattachmentssingledownload",
        f"{_DOCS}/docs/errors-api-reference-v4",
    )
    sign_in = SignIn(
        docs=(f"{_DOCS}/docs/oauth-20-authorization",),
        authorize_url="https://login.wrike.com/oauth2/authorize/v4",
        token_url="https://login.wrike.com/oauth2/token",
        scopes=("amReadOnlyGroup", "wsReadOnly"),
        scope_separator=",",
        rotates=True,
        expires_in=3600,
        answer=lambda: {"host": _HOST},
        keeps={"host": _HOST},
    )
    api_hosts = frozenset({_HOST})
    # The account does not use Selective Sharing, so the readers of a space can read all of it.
    settings = {"locations": [_SPACE], "trust_inherited_sharing": True}
    # The project, two pages of tasks, and the end.
    pages = 4
    main_route = "tasks"
    narrows = True
    long_wait = 60
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        # No list names a task in the recycle bin.
        "delete": Arrives.full,
        "access_lost": Arrives.next,
    }
    unsupported = {"short_limit": _NO_TIME, "rate_limit": _NO_TIME}

    def seed(self) -> None:
        self.count = 0
        # Later changes happen now, the data of the first sync long before.
        self.seeded = False
        self.tasks: dict[str, dict[str, Any]] = {}
        self.comments: list[dict[str, Any]] = []
        self.files: dict[str, dict[str, Any]] = {}
        self.contents: dict[str, bytes] = {}
        self.contacts = {
            key: self._person(key, name, **profile)
            for key, name, profile in (
                (_OLGA, "Olga", {}),
                (_VERA, "Vera", {}),
                (_TIM, "Tim", {}),
                (_EVE, "Eve", {"external": True}),
                (_LEA, "Lea", {"role": "Collaborator"}),
                (_DAN, "Dan", {"active": False}),
            )
        }
        self.groups = {
            _MAKERS: {"id": _MAKERS, "memberIds": [_VERA, _DAN], "childIds": [_NIGHT]},
            _NIGHT: {"id": _NIGHT, "memberIds": [_TIM], "childIds": []},
        }
        for group in self.groups:
            self.contacts[group] = {"id": group, "firstName": group, "type": "Group"}
            self.contacts[group] |= {"deleted": False, "memberIds": []}
        self.spaces = {
            _SPACE: {"id": _SPACE, "title": "Product", "accessType": "Private"},
            _OTHER_SPACE: {"id": _OTHER_SPACE, "title": "People", "accessType": "Private"},
        }
        self.members = {_SPACE: [_OLGA, _MAKERS], _OTHER_SPACE: [_OLGA]}
        self.folders = {
            _ROOT: self._folder(_ROOT, "Root", [], scope="WsRoot"),
            _SPACE: self._folder(_SPACE, "Product", [_ROOT]),
            _OTHER_SPACE: self._folder(_OTHER_SPACE, "People", [_ROOT]),
            _LAUNCH: self._folder(_LAUNCH, "Launch", [_SPACE], sharedIds=[_EVE]),
            _NOTES: self._folder(_NOTES, "Notes", [_SPACE]),
            _PAY: self._folder(_PAY, "Salaries", [_OTHER_SPACE]),
        }
        self.folders[_LAUNCH]["project"] = {"ownerIds": [_OLGA], "status": "Green"}
        self.expected[f"project:{_LAUNCH}"] = Expect(
            "Launch", self._readers([_LAUNCH]), (self.own("About Launch"), "Status: Green")
        )
        self.first = self._task("Printer", self.own("It smokes"), _LAUNCH)
        self._say(self.first, self.own("I bring water"))
        self._attach(self.first, "Plan.txt", self.own("the plan").encode())
        self.second = self._task("Door", self.own("It squeaks"), _NOTES)
        self._task("Window", self.own("It is open"), _LAUNCH, sharedIds=[_LEA])
        self._task("Pay", self.own("It is secret"), _PAY)
        del self.expected[f"task:T{self.count}"]
        self._expect(self.first, "Printer", "It smokes", "I bring water", "Importance: High")
        self.seeded = True

    # -- data ------------------------------------------------------------------------

    def _person(self, key: str, name: str, **profile: Any) -> dict[str, Any]:
        entry = {"accountId": _ACCOUNT, "email": self.person(name.lower()), "role": "User"}
        entry |= {"external": False, "admin": False, "owner": False, "active": True, **profile}
        return {
            "id": key,
            "firstName": self.own(name),
            "lastName": "",
            "type": "Person",
            "deleted": False,
            "profiles": [entry],
        }

    def _folder(self, key: str, title: str, parents: list[str], **more: Any) -> dict[str, Any]:
        moment = iso(self.early())
        return {
            "id": key,
            "accountId": _ACCOUNT,
            "title": title,
            "createdDate": moment,
            "updatedDate": moment,
            "description": self.own(f"About {title}"),
            "sharedIds": [],
            "parentIds": parents,
            "scope": "WsFolder",
            "permalink": f"https://{_HOST}/open.htm?id=1{len(title)}",
            **more,
        }

    def _email(self, key: str) -> str:
        return self.contacts[key]["profiles"][0]["email"]

    def _people(self, ids: list[str]) -> set[str]:
        found: set[str] = set()
        for key in ids:
            if key in self.groups:
                group = self.groups[key]
                found |= self._people(group["memberIds"] + group["childIds"])
            elif self.contacts[key]["profiles"][0]["active"]:
                found.add(self._email(key))
        return found

    def _readers(self, folders: list[str]) -> frozenset[str]:
        found: set[str] = set()
        for key in folders:
            while key != _ROOT:
                found |= self._people(self.folders[key]["sharedIds"])
                found |= self._people(self.members.get(key, []))
                key = self.folders[key]["parentIds"][0]
        return frozenset(found)

    def _task_readers(self, key: str) -> frozenset[str]:
        task = self.tasks[key]
        return self._readers(task["parentIds"]) | self._people(task["sharedIds"])

    def _expect(self, key: str, title: str, *texts: str) -> None:
        self.expected[f"task:{key}"] = Expect(title, self._task_readers(key), texts)

    def _follow(self, key: str) -> None:
        """The readers of a task and its files follow the task."""
        ids = [f"task:{key}"]
        ids += [f"attachment:{f['id']}" for f in self.files.values() if f.get("taskId") == key]
        for item_id in ids:
            want = self.expected.get(item_id)
            if want is not None:
                self.expected[item_id] = Expect(
                    want.title, self._task_readers(key), want.text, want.content
                )

    def _time(self) -> str:
        return iso(self.tick() if self.seeded else self.early())

    def _task(self, title: str, text: str, folder: str, **more: Any) -> str:
        self.count += 1
        key, moment = f"T{self.count}", self._time()
        self.tasks[key] = {
            "id": key,
            "accountId": _ACCOUNT,
            "title": title,
            "description": text,
            "parentIds": [folder],
            "superParentIds": [],
            "superTaskIds": [],
            "sharedIds": [],
            "responsibleIds": [_VERA],
            "status": "Active",
            "importance": "High",
            "createdDate": moment,
            "updatedDate": moment,
            "scope": "WsTask",
            "dates": {"type": "Backlog"},
            "permalink": f"https://{_HOST}/open.htm?id={self.count}",
            "hasAttachments": False,
            **more,
        }
        self._expect(key, title, text)
        return key

    def _say(self, task: str, text: str) -> None:
        self.count += 1
        entry = {"id": f"C{self.count}", "authorId": _TIM, "taskId": task, "text": text}
        self.comments.append(entry | {"createdDate": self._time()})

    def _attach(self, task: str, name: str, content: bytes, **changes: Any) -> str:
        self.count += 1
        key = f"A{self.count}"
        self.contents[key] = content
        self.files[key] = {
            "id": key,
            "authorId": _TIM,
            "name": name,
            "type": "Wrike",
            "size": len(content),
            "createdDate": self._time(),
            "version": 1,
            "taskId": task,
            **changes,
        }
        self.tasks[task]["hasAttachments"] = True
        readers = self.expected[f"task:{task}"].readers
        self.expected[f"attachment:{key}"] = Expect(name, readers, content=content)
        return f"attachment:{key}"

    def _change(self, key: str, **changes: Any) -> None:
        self.tasks[key].update(changes, updatedDate=self._time())

    def add_item(self, title: str, text: str) -> str:
        return f"task:{self._task(title, text, _LAUNCH)}"

    def edit(self) -> None:
        self._change(self.first, description=self.own("It is on fire"), status="Completed")
        self._say(self.first, self.own("Run"))
        texts = (self.own("It is on fire"), self.own("Run"), "Status: Completed")
        self._expect(self.first, "Printer", *texts)

    def open_up(self) -> None:
        """Already open: the first task is in the project that Eve can read."""

    def restricts(self) -> str:
        return f"task:{self.first}"

    def restrict(self) -> str:
        """Out of the project that the external person reads."""
        secret = self.own("Olga did it")
        self._change(self.first, description=secret, parentIds=[_NOTES])
        want = self.expected[f"task:{self.first}"]
        self.expected[f"task:{self.first}"] = Expect(want.title, want.readers, (secret,))
        self._follow(self.first)
        return secret

    def rename(self) -> None:
        self._change(self.first, title="Printer is gone")
        self._expect(self.first, "Printer is gone", self.own("It smokes"))

    def move(self) -> None:
        self._change(self.first, parentIds=[_NOTES])
        self._follow(self.first)

    def delete(self) -> None:
        self.tasks[self.first].update(scope="RbTask", updatedDate=self._time())
        del self.expected[f"task:{self.first}"]
        for key in [k for k, f in self.files.items() if f.get("taskId") == self.first]:
            del self.files[key], self.expected[f"attachment:{key}"]

    def access_lost(self) -> None:
        self.groups[_NIGHT]["memberIds"] = []
        for key in self.tasks:
            self._follow(key)
        want = self.expected[f"project:{_LAUNCH}"]
        self.expected[f"project:{_LAUNCH}"] = Expect(
            want.title, self._readers([_LAUNCH]), want.text
        )

    def add_sparse(self) -> None:
        key = self._task("", "", _NOTES)
        for name in ("description", "importance", "dates", "responsibleIds", "permalink"):
            del self.tasks[key][name]
        self._expect(key, "Untitled task", "Status: Active")

    def add_odd(self) -> None:
        for name, changes in (
            ("Huge.pdf", {"size": 900_000_000}),
            ("Empty.txt", {"size": 0}),
            ("Photo.png", {}),
            ("Shared.pdf", {"type": "Google", "size": -1}),
        ):
            del self.expected[self._attach(self.second, name, b"x", **changes)]
        item_id = self._attach(self.second, "Broken.txt", b"x")
        del self.contents[item_id.partition(":")[2]]
        self.expected[item_id] = Expect("Broken.txt", self._task_readers(self.second))

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def _error(status: int, error: str) -> Answer:
        return Answer(status, json={"error": error, "errorDescription": "simulated"})

    def rate_limited(self, seconds: int) -> Answer:
        return self._error(429, "too_many_requests")

    def unauthorized(self) -> Answer:
        return self._error(401, "not_authorized")

    def is_signed_in(self, call: Call) -> bool:
        return call.headers.get("authorization") == f"bearer {self.auth.access}"

    @staticmethod
    def _data(kind: str, rows: list[Any], **more: Any) -> Answer:
        return Answer(200, json={"kind": kind, "data": rows, **more})

    def _some(self, kind: str, store: dict[str, Any], ids: str) -> Answer:
        wanted = ids.split(",")
        check(1 <= len(wanted) <= 100, "too many ids")
        if any(key not in store for key in wanted):
            return self._error(404, "resource_not_found")
        return self._data(kind, [store[key] for key in wanted])

    @route("GET", f"{_API}/account")
    def _account(self, call: Call) -> Answer:
        subscription = {"type": "Business", "suspended": False}
        return self._data("accounts", [{"id": _ACCOUNT, "subscription": subscription}])

    @route("GET", f"{_API}/contacts")
    def _contacts(self, call: Call) -> Answer:
        return self._data("contacts", list(self.contacts.values()))

    @route("GET", f"{_API}/groups/{{key}}")
    def _group(self, call: Call, key: str) -> Answer:
        return self._some("groups", self.groups, key)

    @route("GET", f"{_API}/spaces", optional=("withArchived",))
    def _spaces(self, call: Call) -> Answer:
        return self._data("spaces", list(self.spaces.values()))

    @route("GET", f"{_API}/spaces/{{key}}", optional=("fields",))
    def _one_space(self, call: Call, key: str) -> Answer:
        _fields(call, {"members"})
        if key not in self.spaces:
            return self._error(404, "resource_not_found")
        members = [{"id": entry, "isManager": False} for entry in self.members[key]]
        return self._data("spaces", [{**self.spaces[key], "members": members}])

    def _tree_entry(self, key: str) -> dict[str, Any]:
        folder = self.folders[key]
        children = [k for k, f in self.folders.items() if key in f["parentIds"]]
        entry = {"id": key, "title": folder["title"], "childIds": children}
        entry |= {"scope": folder["scope"], "space": key in self.spaces}
        if "project" in folder:
            entry["project"] = folder["project"]
        return entry

    def _below(self, key: str) -> list[str]:
        found = [key]
        for child, folder in self.folders.items():
            if key in folder["parentIds"]:
                found += self._below(child)
        return found

    @route("GET", f"{_API}/folders")
    def _tree(self, call: Call) -> Answer:
        return self._data("folderTree", [self._tree_entry(key) for key in self.folders])

    @route("GET", f"{_API}/folders/{{key}}/folders")
    def _subtree(self, call: Call, key: str) -> Answer:
        if key not in self.folders:
            return self._error(404, "resource_not_found")
        return self._data("folderTree", [self._tree_entry(k) for k in self._below(key)])

    @route("GET", f"{_API}/folders/{{ids}}", optional=("descriptionFormat",))
    def _some_folders(self, call: Call, ids: str) -> Answer:
        return self._some("folders", self.folders, ids)

    @route(
        "GET",
        f"{_API}/folders/{{key}}/tasks",
        optional=(
            "descendants",
            "subTasks",
            "sortField",
            "sortOrder",
            "pageSize",
            "nextPageToken",
            "fields",
            "updatedDate",
            "descriptionFormat",
        ),
    )
    def _tasks(self, call: Call, key: str) -> Answer:
        if key not in self.folders:
            return self._error(404, "resource_not_found")
        _fields(
            call,
            {"description", "hasAttachments", "parentIds", "sharedIds", "superParentIds"}
            | {"superTaskIds", "responsibleIds"},
        )
        check(call.query.get("sortField", "CreatedDate") == "CreatedDate", "another sorting")
        check(call.query.get("descendants") in {None, "true", "false"}, "descendants is a flag")
        folders = set(self._below(key) if call.query.get("descendants") == "true" else [key])
        start, end = _range(call, "updatedDate") if "updatedDate" in call.query else (None, None)
        rows = [
            task
            for task in self.tasks.values()
            if task["scope"] == "WsTask"
            and folders & set(task["parentIds"])
            and _within(task["updatedDate"], start, end)
        ]
        limit = int(call.query.get("pageSize", "1000"))
        check(1 <= limit <= 1000, "pageSize is at most 1000")
        same = {k: v for k, v in call.query.items() if k != "nextPageToken"}
        shown, token = self.paging.cut(
            f"{call.path}?{sorted(same.items())}",
            rows,
            limit=limit,
            token=call.query.get("nextPageToken"),
            main=True,
        )
        return self._data("tasks", shown, **({"nextPageToken": token} if token else {}))

    @route("GET", f"{_API}/tasks/{{ids}}", optional=("descriptionFormat",))
    def _some_tasks(self, call: Call, ids: str) -> Answer:
        return self._some("tasks", self.tasks, ids)

    @route("GET", f"{_API}/tasks/{{key}}/comments", optional=("plainText",))
    def _task_comments(self, call: Call, key: str) -> Answer:
        if key not in self.tasks:
            return self._error(404, "resource_not_found")
        return self._data("comments", [c for c in self.comments if c["taskId"] == key])

    @route("GET", f"{_API}/comments", optional=("createdDate", "limit", "plainText"))
    def _new_comments(self, call: Call) -> Answer:
        start, end = _range(call, "createdDate")
        check(start and end and end - start <= timedelta(days=7), "at most seven days")
        rows = [c for c in self.comments if _within(c["createdDate"], start, end)]
        return self._data("comments", rows[: int(call.query.get("limit", "1000"))])

    @route("GET", f"{_API}/attachments", optional=("createdDate",))
    def _new_files(self, call: Call) -> Answer:
        check("createdDate" in call.query, "createdDate is required for the account")
        start, end = _range(call, "createdDate")
        check(start and end and end - start < timedelta(days=31), "less than 31 days")
        rows = [f for f in self.files.values() if _within(f["createdDate"], start, end)]
        return self._data("attachments", rows)

    @route("GET", f"{_API}/tasks/{{key}}/attachments")
    def _task_files(self, call: Call, key: str) -> Answer:
        if key not in self.tasks:
            return self._error(404, "resource_not_found")
        rows = [f for f in self.files.values() if f.get("taskId") == key]
        return self._data("attachments", rows)

    @route("GET", f"{_API}/folders/{{key}}/attachments")
    def _folder_files(self, call: Call, key: str) -> Answer:
        rows = [f for f in self.files.values() if f.get("folderId") == key]
        return self._data("attachments", rows)

    @route("GET", f"{_API}/attachments/{{key}}")
    def _one_file(self, call: Call, key: str) -> Answer:
        return self._some("attachments", self.files, key)

    @route("GET", f"{_API}/attachments/{{key}}/download")
    def _content(self, call: Call, key: str) -> Answer:
        if key not in self.contents:
            return self._error(404, "resource_not_found")
        return Answer(200, content=self.contents[key])


SIMULATION = Wrike
