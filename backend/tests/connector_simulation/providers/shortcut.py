"""A Shortcut workspace with stories, epics, an iteration, an objective, and a Doc.

Written from the REST API v4 reference: a read-only Bearer token of one workspace, GET only,
cursor pages where a cursor is the only parameter, and nested lists that hold the first entries.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import uuid
from typing import Any

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_REFERENCE = "https://developer.shortcut.com/api/rest/v4"
_HOST = "api.app.shortcut.com"
_BASE = "/api/v4"
_LIST = ("cursor", "limit", "filter", "order_by", "order_dir")
_KINDS = {
    "stories": "story",
    "epics": "epic",
    "iterations": "iteration",
    "objectives": "objective",
    "documents": "doc",
}
# Which of them may be asked for archived records.
_FILTERS = ("exclude_archived", "include_archived")
_ORDERS = {"created_at", "updated_at", "position", "start_date"}


def _uuid(*parts: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(parts)))


class ApiToken(SignInServer):
    """A token from the account settings: no browser, no refresh."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.renew()

    def _token(self, number: int) -> str:
        return f"sct_r_{self.tag}_simulated-placeholder-{number}-end"

    def renew(self) -> None:
        self.generation += 1
        self.access = self._token(self.generation)

    def end_access(self) -> None:
        self.access = "revoked"

    def secrets(self) -> list[str]:
        return [self._token(number) for number in range(1, self.generation + 1)]


class Shortcut(Service):
    key = "shortcut"
    docs = (_REFERENCE, f"{_REFERENCE}/shortcut.openapi.json")
    api_hosts = frozenset({_HOST})
    pages = 6
    main_route = "listing"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.second,
        "access_lost": Arrives.next,
    }
    unsupported = {"refresh": "an API token has no refresh"}
    settings = {"include_documents": True}

    def __init__(self, name: str) -> None:
        self.sign_in = SignIn(
            docs=(_REFERENCE,),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: ApiToken = ApiToken(name, self.sign_in)
        self.sign_in.keeps["api_token"] = self.auth.access

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {"api_token": f"sct_r_{self.name}_{wrong}" if wrong else self.auth.access}

    def knows(self, call: Call) -> bool:
        return f"_{self.name}_" in call.everything()

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(
            429,
            headers={"retry-after": str(seconds)},
            json={"message": "slow down", "tag": "throttle_limit_breach"},
        )

    # -- the account ---------------------------------------------------------------

    def seed(self) -> None:
        self.workspace = _uuid(self.name, "workspace")
        self.members: list[dict[str, Any]] = []
        for who, role in (("olga", "owner"), ("vera", "member"), ("oskar", "observer")):
            self._member(who, role)
        self._member("dora", "member", disabled=True)
        self._member("korey", "member", agent={"assignable": True, "mentionable": True})
        self.records: dict[str, dict[str, dict[str, Any]]] = {kind: {} for kind in _KINDS.values()}
        self.broken: set[str] = set()
        self.next_id = 0
        self.cursors: dict[str, tuple[dict[str, str], str]] = {}
        self.plan = self._add("story", "Plan", "Welcome to the plan")
        self.goals = self._add("story", "Goals", "Ship in spring")
        self.notes = self._add("story", "Notes", "Weekly meeting")
        self._record(self.plan)["comments_"].append(self._comment("Looks fine to me"))
        self._record(self.plan)["tasks_"].append(self._task("Call the printer"))
        self._say(self.plan, "Looks fine to me", "Call the printer")
        self.launch = self._add("epic", "Launch", "All that launch needs")
        thread = self._comment("Who writes the text?")
        thread["replies_"].append(self._comment("Vera does"))
        self._record(self.launch)["comments_"].append(thread)
        self._say(self.launch, "Who writes the text?", "Vera does")
        self.sprint = self._add("iteration", "Sprint", "Two weeks of polish")
        self.aim = self._add("objective", "Aim", "Be found by search")
        self.handbook = self._add("doc", "Handbook", "How we work")

    def _member(self, who: str, role: str, **more: Any) -> None:
        self.members.append(
            {
                "id": _uuid(self.name, who),
                "name": self.own(who),
                "email_address": self.person(who),
                "role": role,
                "disabled": False,
                **more,
            }
        )

    def _readers(self, kind: str) -> Any:
        if kind == "doc":
            return UNKNOWN
        return frozenset(
            m["email_address"] for m in self.members if not m["disabled"] and not m.get("agent")
        )

    def _when(self) -> str:
        return iso(self.tick() if hasattr(self, "handbook") else self.early())

    def _comment(self, text: str) -> dict[str, Any]:
        self.next_id += 1
        return {
            "id": 9000 + self.next_id,
            "author": {"name": self.own("Vera")},
            "text": self.own(text),
            "deleted": False,
            "created_at": self._when(),
            "replies_": [],
        }

    def _task(self, text: str) -> dict[str, Any]:
        self.next_id += 1
        return {
            "id": 7000 + self.next_id,
            "description": self.own(text),
            "completed": False,
            "position": self.next_id,
        }

    def _add(self, kind: str, name: str, text: str, *, title: str = "") -> str:
        self.next_id += 1
        number = _uuid(self.name, str(self.next_id)) if kind == "doc" else str(self.next_id)
        title = title or self.own(name)
        body = text if name == "" else self.own(text)
        row: dict[str, Any] = {
            "id": number if kind == "doc" else int(number),
            "title" if kind == "doc" else "name": title,
            "content_markdown" if kind == "doc" else "description": body,
            "archived": False,
            "created_at": self._when(),
            "comments_": [],
            "tasks_": [],
        }
        row["updated_at"] = row["created_at"]
        if kind == "story":
            row |= {"story_type": "feature", "workflow_state": {"name": "To do"}}
        self.records[kind][number] = row
        item_id = f"{kind}:{self.workspace}:{number}"
        self.expected[item_id] = Expect(title, self._readers(kind), (body,))
        return item_id

    def _record(self, item_id: str) -> dict[str, Any]:
        kind, _, number = item_id.split(":")
        return self.records[kind][number]

    def _say(self, item_id: str, *texts: str) -> None:
        """More text Rudix must hold about an item."""
        want = self.expected[item_id]
        more = tuple(self.own(text) for text in texts)
        self.expected[item_id] = Expect(want.title, want.readers, (*want.text, *more))

    def add_item(self, title: str, text: str) -> str:
        item_id = self._add("story", "", text, title=title)
        return item_id

    def edit(self) -> None:
        row = self._record(self.plan)
        row.update(description=self.own("A new welcome"), updated_at=self._when())
        # A new comment, which may leave the time of the story as it was.
        goals = self._record(self.goals)
        goals["comments_"].append(self._comment("Later than planned"))
        want = self.expected[self.plan]
        texts = (row["description"], *want.text[1:])
        self.expected[self.plan] = Expect(want.title, want.readers, texts)
        self._say(self.goals, "Later than planned")

    def rename(self) -> None:
        title = self.own("Another name")
        self._record(self.plan).update(name=title, updated_at=self._when())
        want = self.expected[self.plan]
        self.expected[self.plan] = Expect(title, want.readers, (title, *want.text))

    def move(self) -> None:
        """A story joins an epic."""
        epic = self._record(self.launch)
        self._record(self.goals).update(epic={"name": epic["name"]}, updated_at=self._when())
        self._say(self.goals, "Launch")

    def delete(self) -> None:
        for item_id in (self.goals, self.sprint):
            kind, _, number = item_id.split(":")
            del self.records[kind][number]
            del self.expected[item_id]

    def access_lost(self) -> None:
        for member in self.members:
            if member["email_address"] == self.person("oskar"):
                member["disabled"] = True
        for item_id, want in list(self.expected.items()):
            readers = self._readers(item_id.split(":")[0])
            self.expected[item_id] = Expect(want.title, readers, want.text, want.content)

    def add_sparse(self) -> None:
        item_id = self._add("story", "Bare", "only text")
        row = self._record(item_id)
        for name in ("updated_at", "created_at", "story_type", "workflow_state", "archived"):
            del row[name]

    def add_odd(self) -> None:
        broken = self._add("story", "Broken", "cannot be read")
        self.broken.add(broken.split(":")[2])
        self.expected[broken] = Expect(self.own("Broken"), self._readers("story"))
        nameless = self._add("story", "", "a story without a name", title=" ")
        number = nameless.split(":")[2]
        self.expected[nameless] = Expect(
            f"Story {number}", self._readers("story"), ("a story without a name",)
        )
        self.records["story"]["999999"] = {"name": self.own("No id")}

    # -- the API ---------------------------------------------------------------------

    def is_signed_in(self, call: Call) -> bool:
        return call.headers.get("authorization") == f"Bearer {self.auth.access}"

    def check_call(self, call: Call) -> None:
        check(call.host == _HOST, "an unknown host")
        check(call.method == "GET", "a read-only token may only read")

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"message": "Resource not found."})

    def _slug(self, slug: str) -> None:
        check(slug == self.name, "another workspace")

    def _nested(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        first = [{k: v for k, v in row.items() if k != "replies_"} for row in rows[:10]]
        return {
            "total_items": len(rows),
            "current_items": len(first),
            "entities": first,
            "list_url": f"https://{_HOST}{_BASE}",
        }

    def _body(self, kind: str, row: dict[str, Any], *, content: bool = False) -> dict[str, Any]:
        body = {k: v for k, v in row.items() if not k.endswith("_")}
        if kind == "doc":
            if not content:
                body.pop("content_markdown", None)
            return body
        if "id" in row:
            body["app_url"] = f"https://app.shortcut.com/{self.name}/{kind}/{row['id']}"
        if kind in ("story", "epic"):
            comments = self._nested(row.get("comments_", []))
            # The nested list of a comment has no author and no time.
            comments["entities"] = [
                {"id": c["id"], "text": c["text"], "deleted": c["deleted"]}
                for c in comments["entities"]
            ]
            body["comments"] = comments
        if kind == "story":
            body["checklist_items"] = self._nested(row.get("tasks_", []))
        return body

    def _list(
        self, call: Call, name: str, rows: list[Any], *, limit: int, main: bool = False
    ) -> Answer:
        token = call.query.get("cursor")
        shown, after = self.paging.cut(name, rows, limit=limit, token=token, main=main)
        body: dict[str, Any] = {
            "$schema": f"https://{_HOST}{_BASE}/schemas/list.json",
            "entities": shown,
            "current_items": len(shown),
            "current_page": 1,
            "total_items": len(rows),
            "total_pages": 1,
        }
        if after:
            self.cursors[after] = (self._query(call), name)
            body["next_page_url"] = f"https://{_HOST}{call.path}?cursor={after}"
        return Answer(200, json=body)

    def _query(self, call: Call) -> dict[str, str]:
        """The parameters of a listing: with a cursor, those of its first request."""
        token = call.query.get("cursor")
        if token is None:
            check(1 <= int(call.query.get("limit", "10")) <= 100, "a limit out of range")
            return dict(call.query)
        check(set(call.query) == {"cursor"}, "a cursor comes with other parameters")
        check(token in self.cursors, "a cursor nobody handed out")
        return self.cursors[token][0]

    @route("GET", f"{_BASE}/whoami")
    def _whoami(self, call: Call) -> Answer:
        entity = {
            "authorization": {"scopes": ["read"]},
            "member": {"id": self.members[0]["id"]},
            "workspace": {"id": self.workspace, "slug": self.name},
        }
        return Answer(200, json={"$schema": "whoami", "entity": entity})

    @route("GET", f"{_BASE}/{{slug}}/members", optional=_LIST)
    def _members(self, call: Call, slug: str) -> Answer:
        self._slug(slug)
        query = self._query(call)
        wanted = query.get("filter", "exclude_disabled")
        check(wanted in ("exclude_disabled", "include_disabled"), "an unknown filter")
        rows = [m for m in self.members if wanted == "include_disabled" or not m["disabled"]]
        return self._list(call, call.path, rows, limit=int(query.get("limit", "10")))

    @route("GET", f"{_BASE}/{{slug}}/{{collection}}", optional=_LIST)
    def _listing(self, call: Call, slug: str, collection: str) -> Answer:
        self._slug(slug)
        check(collection in _KINDS, "an unknown list")
        kind, query = _KINDS[collection], self._query(call)
        archived = query.get("filter", "")
        if kind == "iteration":
            check(archived in ("", "all"), "iterations have no archived filter")
        else:
            check(archived in _FILTERS, "an unknown filter")
        check(query.get("order_by", "created_at") in _ORDERS, "an unknown order")
        rows = [
            self._body(kind, row)
            for row in self.records[kind].values()
            if archived != "exclude_archived" or not row.get("archived")
        ]
        limit = int(query.get("limit", "10"))
        return self._list(call, call.path, rows, limit=limit, main=kind == "story")

    def _find(self, slug: str, collection: str, number: str) -> dict[str, Any] | None:
        self._slug(slug)
        check(collection in _KINDS, "an unknown list")
        return self.records[_KINDS[collection]].get(number)

    @route("GET", f"{_BASE}/{{slug}}/{{collection}}/{{number}}", optional=("content_format",))
    def _one(self, call: Call, slug: str, collection: str, number: str) -> Answer:
        row = self._find(slug, collection, number)
        if row is None:
            return self._missing()
        if number in self.broken:
            return Answer(403, json={"message": "no", "tag": "forbidden"})
        content = call.query.get("content_format") == "markdown"
        check(content or "content_format" not in call.query, "an unknown format")
        entity = self._body(_KINDS[collection], row, content=content)
        return Answer(200, json={"$schema": "entity", "entity": entity})

    def _children(self, call: Call, name: str, rows: list[dict[str, Any]]) -> Answer:
        query = self._query(call)
        shown = [{k: v for k, v in row.items() if k != "replies_"} for row in rows]
        return self._list(call, name, shown, limit=int(query.get("limit", "10")))

    @route("GET", f"{_BASE}/{{slug}}/{{collection}}/{{number}}/comments", optional=_LIST)
    def _comments(self, call: Call, slug: str, collection: str, number: str) -> Answer:
        check(collection in ("stories", "epics"), "no comments there")
        row = self._find(slug, collection, number)
        if row is None:
            return self._missing()
        rows = row["comments_"]
        if collection == "epics":
            rows = [{**comment, "comments": self._replies(comment["replies_"])} for comment in rows]
        return self._children(call, call.path, rows)

    def _replies(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        slim = [{"id": r["id"], "text": r["text"], "deleted": r["deleted"]} for r in rows]
        return {"total_items": len(rows), "current_items": len(slim), "entities": slim}

    @route(
        "GET", f"{_BASE}/{{slug}}/epics/{{number}}/comments/{{comment}}/comments", optional=_LIST
    )
    def _thread(self, call: Call, slug: str, number: str, comment: str) -> Answer:
        row = self._find(slug, "epics", number)
        found = [c for c in (row or {}).get("comments_", []) if str(c["id"]) == comment]
        if not found:
            return self._missing()
        return self._children(call, call.path, found[0]["replies_"])

    @route("GET", f"{_BASE}/{{slug}}/stories/{{number}}/checklist-items", optional=_LIST)
    def _tasks(self, call: Call, slug: str, number: str) -> Answer:
        row = self._find(slug, "stories", number)
        if row is None:
            return self._missing()
        return self._children(call, call.path, row["tasks_"])


SIMULATION = Shortcut
