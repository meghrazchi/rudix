"""A ClickUp Workspace, written from the public API reference.

The account is on a plan with 100 calls a minute. Get Filtered Team Tasks returns 100 tasks a
page; the simulation returns three, and the connector may rely on ``last_page`` only.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developer.clickup.com"
_API = "api.clickup.com"
_FILES = "t9001.p.clickup-attachments.com"
_V2 = "/api/v2"
_V3 = "/api/v3/workspaces/{workspace}"
_ACL = _V3 + "/task/{task}/acls/effective"
_WORKSPACE, _ELSEWHERE = "9001", "9002"
_OPEN, _CLOSED, _OTHER = "111", "222", "333"
_PAGE = 3
_NAMES = {1: "olga", 2: "vera", 3: "tim", 4: "gina", 5: "lou"}


def _ms(moment: datetime) -> str:
    return str(int(moment.timestamp() * 1000))


class ClickUp(Service):
    key = "clickup"
    docs = (
        f"{_DOCS}/docs/rate-limits",
        f"{_DOCS}/docs/common_errors",
        *(
            f"{_DOCS}/reference/{page}"
            for page in (
                *("getauthorizedteams", "getspaces", "getfilteredteamtasks", "gettask"),
                *("gettaskcomments", "getthreadedcomments", "getfolders", "getfolderlesslists"),
                *("publicgeteffectiveacl", "publicgeteffectiveaclentries"),
                *("searchdocspublic", "getdocpublic", "getdocpagespublic", "getpagepublic"),
            )
        ),
    )
    sign_in = SignIn(
        docs=(f"{_DOCS}/docs/authentication", f"{_DOCS}/reference/getaccesstoken"),
        authorize_url="https://app.clickup.com/api",
        token_url="https://api.clickup.com/api/v2/oauth/token",
        scopes=(),
        refresh_extra=None,
        expires_in=None,
    )
    api_hosts = frozenset({_API})
    file_hosts = frozenset({_FILES})
    settings = {
        "spaces": [f"{_WORKSPACE}:{_OPEN}", f"{_WORKSPACE}:{_CLOSED}"],
        "include_docs": True,
    }
    pages = 5
    main_route = "tasks"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        # No list names what left, and sharing does not change ``date_updated``.
        "move": Arrives.full,
        "delete": Arrives.full,
        "access_lost": Arrives.full,
    }
    unsupported = {"refresh": "ClickUp tokens do not expire and there is no refresh token"}

    def seed(self) -> None:
        self.count = 100
        self.tasks: dict[str, dict[str, Any]] = {}
        # Who has an entry on a task or above it, and which tasks are private.
        self.entries: dict[str, list[int]] = {}
        self.private: set[str] = set()
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.replies: dict[str, list[dict[str, Any]]] = {}
        self.attachments: dict[str, list[dict[str, Any]]] = {}
        self.contents: dict[str, bytes] = {}
        self.docs_held: dict[str, dict[str, Any]] = {}
        self.first = self._task(_OPEN, "Printer", self.own("It smokes"))
        said = self._say(self.first, self.own("I bring water"))
        self._reply(said, self.own("Hurry please"))
        self._attach(self.first, "Plan.txt", self.own("the plan").encode())
        self.second = self._task(_CLOSED, "Budget", self.own("It is tight"), private=True)
        self.entries[self.second] = [2, 4, 1]
        self._reshare(self.second)
        done = self._task(_OPEN, "Window", self.own("It is shut"))
        self.tasks[done]["date_closed"] = self.tasks[done]["date_updated"]
        self.tasks[done]["status"] = {"status": "complete", "type": "closed"}
        self._task(_CLOSED, "Door", self.own("It squeaks"))
        self._task(_OTHER, "Salaries", "not chosen")
        self.doc = self._doc("d-1", 4, _OPEN, "Rules", self.own("Be kind"))
        self._doc("d-2", 6, "601", "Notes", self.own("Meet weekly"))
        self._doc("d-3", 4, _OTHER, "Elsewhere", "not chosen")
        self._doc("d-4", 1, self.first, "On a task", "not read")
        self._expect(self.first, "It smokes", "I bring water", "Hurry please")

    # -- data ------------------------------------------------------------------------

    def _id(self, prefix: str) -> str:
        self.count += 1
        return f"{prefix}{self.count}"

    def _task(
        self, space: str, name: str, text: str, *, private: bool = False, fresh: bool = False
    ) -> str:
        task_id = self._id("86a")
        now = _ms(self.tick() if fresh else self.early())
        self.tasks[task_id] = {
            "id": task_id,
            "name": self.own(name),
            "text_content": text,
            "markdown_description": text,
            "status": {"status": "to do", "type": "open"},
            "date_created": now,
            "date_updated": now,
            "date_closed": None,
            "archived": False,
            "assignees": [self._user(2)],
            "tags": [{"name": "office"}],
            "due_date": None,
            "start_date": None,
            "url": f"https://app.clickup.com/t/{task_id}",
            "team_id": _WORKSPACE,
            "space": {"id": space},
            "list": {"id": "601", "name": "Secret list name"},
        }
        self.entries[task_id] = []
        if private:
            self.private.add(task_id)
        self.comments[task_id] = []
        self.attachments[task_id] = []
        self._expect(task_id, text)
        return task_id

    def _say(self, task_id: str, text: str) -> str:
        comment_id = self._id("90")
        self.comments[task_id].insert(0, self._comment(comment_id, text, self.early()))
        return comment_id

    def _comment(self, comment_id: str, text: str, moment: datetime) -> dict[str, Any]:
        return {
            "id": comment_id,
            "comment_text": text,
            "user": self._user(3),
            "date": _ms(moment),
            "reply_count": "0",
        }

    def _reply(self, comment_id: str, text: str) -> None:
        for comment in (c for listed in self.comments.values() for c in listed):
            if comment["id"] == comment_id:
                comment["reply_count"] = "1"
        self.replies[comment_id] = [self._comment(self._id("90"), text, self.early())]

    def _attach(self, task_id: str, name: str, content: bytes, **other: Any) -> str:
        file_id = f"{self._id('att-')}.{name.rpartition('.')[2]}"
        self.attachments[task_id].append(
            {
                "id": file_id,
                "title": name,
                "size": len(content),
                "date": _ms(self.early()),
                "deleted": False,
                "hidden": False,
                "url": f"https://{_FILES}/t9001/{file_id}/file.{self.name}./{name}",
                **other,
            }
        )
        self.contents[file_id] = content
        if not other and name.endswith(".txt"):
            self.expected[f"file:{task_id}:{file_id}"] = Expect(
                name, self._readers(task_id), content=content
            )
        return file_id

    def _doc(self, doc_id: str, kind: int, parent: str, name: str, text: str) -> str:
        page_id = self._id("p-")
        self.docs_held[doc_id] = {
            "doc": {
                "id": doc_id,
                "name": name,
                "parent": {"id": parent, "type": kind},
                "deleted": False,
                "archived": False,
                "public": False,
            },
            "pages": [self._page(doc_id, page_id, self.own(name), text)],
        }
        if kind != 1 and parent != _OTHER:
            self.expected[f"page:{doc_id}:{page_id}"] = Expect(self.own(name), UNKNOWN, (text,))
        return doc_id

    def _page(self, doc_id: str, page_id: str, name: str, text: str) -> dict[str, Any]:
        now = _ms(self.early())
        return {
            "id": page_id,
            "doc_id": doc_id,
            "name": name,
            "content": text,
            "date_created": now,
            "date_updated": now,
            "pages": [],
        }

    def _user(self, number: int) -> dict[str, Any]:
        name = _NAMES[number]
        return {"id": number, "username": self.own(name), "email": self.person(name)}

    def _member(self, number: int) -> dict[str, Any]:
        roles = {1: (1, 0, "owner"), 4: (4, 0, "guest"), 5: (3, 100, "limited_member")}
        role, subtype, key = roles.get(number, (3, 0, "member"))
        return {
            "user": {
                **self._user(number),
                "role": role,
                "role_subtype": subtype,
                "role_key": key,
                "date_joined": "1700000000000",
            }
        }

    def _readers(self, task_id: str) -> frozenset[str]:
        everyone = set() if task_id in self.private else {1, 2, 3}
        return frozenset(self.person(_NAMES[n]) for n in everyone | set(self.entries[task_id]))

    def _expect(self, task_id: str, *text: str) -> None:
        task = self.tasks[task_id]
        if task["space"]["id"] == _OTHER:
            return
        known = self.expected.get(f"task:{task_id}")
        self.expected[f"task:{task_id}"] = Expect(
            task["name"], self._readers(task_id), text or (known.text if known else ())
        )

    def _reshare(self, task_id: str) -> None:
        self._expect(task_id)
        for attachment in self.attachments[task_id]:
            item = f"file:{task_id}:{attachment['id']}"
            if item in self.expected:
                self.expected[item] = Expect(
                    attachment["title"],
                    self._readers(task_id),
                    content=self.contents[attachment["id"]],
                )

    def _change(self, task_id: str, text: str) -> None:
        self.tasks[task_id].update(
            text_content=text, markdown_description=text, date_updated=_ms(self.tick())
        )
        self._expect(task_id, text)

    # -- what happens at ClickUp -----------------------------------------------------

    def add_item(self, title: str, text: str) -> str:
        task_id = self._task(_OPEN, title, text, fresh=True)
        # The names of the scenarios are kept as they are.
        self.tasks[task_id]["name"] = title
        self._expect(task_id, text)
        return f"task:{task_id}"

    def edit(self) -> None:
        text = self.own("It burns")
        self._change(self.first, text)
        self.comments[self.first].insert(
            0, self._comment(self._id("90"), self.own("Water is here"), self.tick())
        )
        self._expect(self.first, text, "Water is here", "Hurry please")

    def rename(self) -> None:
        self.tasks[self.first].update(name=self.own("Copier"), date_updated=_ms(self.tick()))
        self._expect(self.first)

    def move(self) -> None:
        self.tasks[self.first].update(space={"id": _OTHER}, date_updated=_ms(self.tick()))
        for item in [i for i in self.expected if i.split(":")[1] == self.first]:
            del self.expected[item]

    def delete(self) -> None:
        del self.tasks[self.first]
        for item in [i for i in self.expected if i.split(":")[1] == self.first]:
            del self.expected[item]

    def access_lost(self) -> None:
        self.entries[self.second].remove(4)
        self._reshare(self.second)

    def open_up(self) -> None:
        self.entries[self.first] = [4]
        self._reshare(self.first)

    def restricts(self) -> str:
        return f"task:{self.first}"

    def restrict(self) -> str:
        secret = self.own("the safe code is new")
        self.private.add(self.first)
        self.entries[self.first] = [2]
        self._change(self.first, secret)
        self._reshare(self.first)
        return secret

    def add_sparse(self) -> None:
        task_id = self._id("86a")
        self.tasks[task_id] = {"id": task_id, "space": {"id": _OPEN}, "date_updated": "1"}
        self.entries[task_id] = []
        self.comments[task_id] = []
        self.attachments[task_id] = []
        self.expected[f"task:{task_id}"] = Expect(
            "Untitled task", self._readers(task_id), ("Untitled task",)
        )

    def add_odd(self) -> None:
        self._attach(self.first, "Photo.png", b"an image", extension="png")
        self._attach(self.first, "Gone.txt", b"removed", deleted=True)
        self._attach(self.first, "Huge.txt", b"x", size=10**9)
        for name, url in (
            ("Away.txt", "https://files.elsewhere.example.test/a.txt"),
            ("Locked.txt", f"https://{_FILES}/locked/Locked.txt"),
        ):
            file_id = self._attach(self.first, name, b"unreadable", url=url)
            self.expected[f"file:{self.first}:{file_id}"] = Expect(name, self._readers(self.first))

    # -- the API ---------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        reset = math.ceil(time.time()) + seconds
        return Answer(
            429,
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)},
            json={"err": "Rate limit reached", "ECODE": "APP_002"},
        )

    def unauthorized(self) -> Answer:
        return Answer(401, json={"err": "Token invalid", "ECODE": "OAUTH_025"})

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"err": "Not found", "ECODE": "ITEM_015"})

    @route("GET", _V2 + "/team", host=_API)
    def _teams(self, call: Call) -> Answer:
        members = [self._member(number) for number in _NAMES]
        return Answer(
            200,
            json={
                "teams": [
                    {"id": _WORKSPACE, "name": self.own("Makers"), "members": members},
                    {"id": _ELSEWHERE, "name": "Second", "members": members[:1]},
                ]
            },
        )

    @route("GET", _V2 + "/team/{workspace}/space", optional=("archived",), host=_API)
    def _spaces(self, call: Call, workspace: str) -> Answer:
        names = {_OPEN: "Office", _CLOSED: "Money", _OTHER: "People"}
        if workspace == _ELSEWHERE:
            names = {"999": "Side"}
        spaces = [
            {"id": key, "name": value, "private": key == _CLOSED} for key, value in names.items()
        ]
        return Answer(200, json={"spaces": spaces})

    @route(
        "GET",
        _V2 + "/team/{workspace}/task",
        query=("page", "space_ids[]"),
        optional=(
            *("order_by", "subtasks", "include_closed", "include_markdown_description"),
            "date_updated_gt",
        ),
        host=_API,
    )
    def _tasks(self, call: Call, workspace: str) -> Answer:
        check(workspace == _WORKSPACE, "another Workspace")
        check(call.query.get("order_by") in ("id", "created", "updated", "due_date"), "order_by")
        spaces = call.query["space_ids[]"].split(",")
        since = int(call.query.get("date_updated_gt", "0"))
        found = sorted(
            (
                task
                for task in self.tasks.values()
                if task["space"]["id"] in spaces
                and int(task["date_updated"]) > since
                and (call.query.get("include_closed") == "true" or not task.get("date_closed"))
            ),
            key=lambda task: task["id"],
        )
        number = int(call.query["page"])
        start = number * _PAGE
        quirk = self.paging.quirk
        if quirk:
            self.paging.quirk_used = True
        if quirk == "endless":
            return Answer(200, json={"tasks": found[:_PAGE], "last_page": False})
        if quirk == "empty_page":
            # A page on which nothing is left to show, before all the others.
            if number == 0:
                return Answer(200, json={"tasks": [], "last_page": False})
            start -= _PAGE
        if quirk == "repeated_item" and number:
            start -= 1
        shown = found[start : start + _PAGE]
        return Answer(200, json={"tasks": shown, "last_page": start + _PAGE >= len(found)})

    @route("GET", _V2 + "/task/{task}", optional=("include_markdown_description",), host=_API)
    def _task_by_id(self, call: Call, task: str) -> Answer:
        if task not in self.tasks:
            return self._missing()
        return Answer(200, json={**self.tasks[task], "attachments": self.attachments[task]})

    @route("GET", _V2 + "/task/{task}/comment", optional=("start", "start_id"), host=_API)
    def _task_comments(self, call: Call, task: str) -> Answer:
        if task not in self.tasks:
            return self._missing()
        check(("start" in call.query) == ("start_id" in call.query), "start and start_id")
        listed = self.comments[task]
        if "start_id" in call.query:
            ids = [comment["id"] for comment in listed]
            listed = listed[ids.index(call.query["start_id"]) + 1 :]
        return Answer(200, json={"comments": listed[:25]})

    @route("GET", _V2 + "/comment/{comment}/reply", host=_API)
    def _thread(self, call: Call, comment: str) -> Answer:
        return Answer(200, json={"comments": self.replies.get(comment, [])})

    @route("GET", _ACL, host=_API)
    def _effective(self, call: Call, workspace: str, task: str) -> Answer:
        check(workspace == _WORKSPACE, "another Workspace")
        if task not in self.tasks:
            return self._missing()
        private = task in self.private
        data = {"id": task, "object_type": "task", "effective_private": private}
        if not private:
            data["effective_default_permission_level"] = 4
        return Answer(200, json={"data": data})

    @route("GET", _ACL + "/entries", optional=("limit", "cursor"), host=_API)
    def _effective_entries(self, call: Call, workspace: str, task: str) -> Answer:
        check(1 <= int(call.query.get("limit", "50")) <= 100, "limit is 1 to 100")
        rows = [{"id": str(n), "permission_level": 4} for n in self.entries.get(task, [])]
        shown, cursor = self.paging.cut(
            f"acl:{task}", rows, limit=2, token=call.query.get("cursor")
        )
        return Answer(200, json={"data": shown, "next_cursor": cursor or ""})

    @route("GET", _V2 + "/space/{space}/folder", optional=("archived",), host=_API)
    def _folders(self, call: Call, space: str) -> Answer:
        folders = [{"id": "501", "name": "Plans", "lists": [{"id": "602", "name": "Next"}]}]
        return Answer(200, json={"folders": folders if space == _OPEN else []})

    @route("GET", _V2 + "/space/{space}/list", optional=("archived",), host=_API)
    def _lists(self, call: Call, space: str) -> Answer:
        lists = [{"id": "601", "name": "Inbox"}]
        return Answer(200, json={"lists": lists if space == _OPEN else []})

    @route("GET", _V3 + "/docs", optional=("limit", "cursor"), host=_API)
    def _docs_list(self, call: Call, workspace: str) -> Answer:
        check(1 <= int(call.query.get("limit", "50")) <= 100, "limit is 1 to 100")
        rows = [held["doc"] for held in self.docs_held.values()]
        shown, cursor = self.paging.cut("docs", rows, limit=10, token=call.query.get("cursor"))
        return Answer(200, json={"docs": shown, "next_cursor": cursor or ""})

    @route("GET", _V3 + "/docs/{doc}", host=_API)
    def _doc_by_id(self, call: Call, workspace: str, doc: str) -> Answer:
        held = self.docs_held.get(doc)
        return Answer(200, json=held["doc"]) if held else self._missing()

    @route(
        "GET", _V3 + "/docs/{doc}/pages", optional=("max_page_depth", "content_format"), host=_API
    )
    def _doc_pages(self, call: Call, workspace: str, doc: str) -> Answer:
        check(call.query.get("content_format", "text/md") in ("text/md", "text/plain"), "format")
        held = self.docs_held.get(doc)
        return Answer(200, json=held["pages"]) if held else self._missing()

    @route("GET", _V3 + "/docs/{doc}/pages/{page}", optional=("content_format",), host=_API)
    def _doc_page(self, call: Call, workspace: str, doc: str, page: str) -> Answer:
        held = self.docs_held.get(doc, {"pages": []})
        found = [entry for entry in held["pages"] if entry["id"] == page]
        return Answer(200, json=found[0]) if found else self._missing()

    @route("GET", "/{path:path}", host=_FILES)
    def _file(self, call: Call, path: str) -> Answer:
        check("authorization" not in call.headers, "the file host gets no token")
        parts = path.split("/")
        if parts[0] != "t9001":
            return Answer(403)  # a Workspace that asks for a login for this file
        return Answer(200, content=self.contents[parts[1]])


SIMULATION = ClickUp
