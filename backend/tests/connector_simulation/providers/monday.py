"""A monday.com account on the Standard plan."""
# ruff: noqa: RUF012

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route
from tests.test_connector_monday_graphql import execute

_API = "https://developer.monday.com/api-reference"
ROADMAP, DEALS, HANDBOOK, SECRET, CONCEPT = "1001", "1002", "1003", "1009", "2001"
TEAM, CLOSED = "501", "700"
PEOPLE = {"11": "ann", "12": "ben", "13": "cora", "14": "dan", "15": "gus", "16": "gina"}
GUEST = "16"
FILES = "files-monday-com.s3.amazonaws.com"


class Monday(Service):
    key = "monday"
    docs = (
        *(f"{_API}/docs/{page}" for page in ("rate-limits", "error-handling", "api-versioning")),
        *(
            f"{_API}/reference/{page}"
            for page in (
                *("boards", "items", "items-page", "next-items-page", "column-values-v2"),
                *("updates", "replies", "docs", "export-markdown-from-doc", "assets-1"),
                *("users", "teams", "workspaces", "activity-logs", "account", "me"),
            )
        ),
    )
    sign_in = SignIn(
        docs=("https://developer.monday.com/apps/docs/oauth-2-1",),
        authorize_url="https://auth.monday.com/oauth2/authorize",
        token_url="https://auth.monday.com/oauth_ms/oauth/token",
        scopes=(
            *("account:read", "assets:read", "boards:read", "docs:read", "me:read"),
            *("teams:read", "updates:read", "users:read", "workspaces:read"),
        ),
        pkce=True,
        rotates=True,
        expires_in=86400,
        revoke=Revoke(
            "POST",
            "https://auth.monday.com/oauth_ms/oauth/revoke",
            "json",
            answer={"success": True},
        ),
        answer=lambda: {"token_type": "bearer", "region": "us"},
    )
    api_hosts = frozenset({"api.monday.com"})
    file_hosts = frozenset({FILES})
    settings = {"board_ids": [ROADMAP, DEALS, HANDBOOK]}
    pages = 7
    main_route = "BoardItems"
    arrives = dict.fromkeys(
        ("edit", "new", "rename", "move", "delete", "access_lost"), Arrives.next
    )

    def seed(self) -> None:
        self.boards: dict[str, dict[str, Any]] = {}
        self.items: dict[str, dict[str, Any]] = {}
        self.texts: dict[str, dict[str, Any]] = {}  # docs by object id
        self.assets: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        self.logs: list[tuple[datetime, str, str, Any]] = []
        self.snapshots: dict[str, list[dict[str, Any]]] = {}
        self.team = ["14"]
        self.account = {"id": "77", "tier": "standard", "is_during_trial": False}
        self.last_id = 3000
        self._board(ROADMAP, self.own("Roadmap"), "public")
        self._board(DEALS, self.own("Deals"), "private", subscribers=["12"], teams=[TEAM])
        self._board(HANDBOOK, self.own("Handbook"), "public", workspace=CLOSED)
        self._board(SECRET, "Secret", "private")
        self._doc(CONCEPT, self.own("Concept"), f"# Idea\n{self.own('sell more')}\n![chart](x)")
        self.first = self._item(ROADMAP, self.own("Launch plan"), self.own("In May"))
        self.items[self.first]["column_values"] += [
            self._value("doc", "Concept", "doc", None, __typename="DocValue")
            | {"file": {"object_id": CONCEPT}},
            self._value("mirror", "Budget", "mirror", "of another board"),
        ]
        self.items[self.first]["subitems"] = [
            {"id": "3901", "name": "Invite guests", "column_values": []}
        ]
        self.second = self._item(ROADMAP, self.own("Price list"), self.own("See the file"))
        self.file = self._file(self.second, "Prices.txt", self.own("Coffee 3 EUR"))
        self.third = self._item(ROADMAP, self.own("Retro"), self.own("What went well"))
        self.contract = self._item(DEALS, self.own("Contract"), self.own("Two years"))
        self.comment(self.contract, self.own("Signed today"), self.early())
        self._item(HANDBOOK, self.own("Holidays"), self.own("30 days"))
        self._item(SECRET, "Secret", "not chosen")
        self.expect()

    # -- data ------------------------------------------------------------------------

    def _id(self) -> str:
        self.last_id += 1
        return str(self.last_id)

    def _board(
        self,
        board_id: str,
        name: str,
        board_kind: str,
        *,
        subscribers: list[str] | None = None,
        teams: list[str] | None = None,
        workspace: str | None = None,
        kind: str = "board",
    ) -> None:
        self.boards[board_id] = {
            "id": board_id,
            "name": name,
            "state": "active",
            "type": kind,
            "board_kind": board_kind,
            "workspace_id": workspace,
            "owners": ["11"],
            "subscribers": ["11", *(subscribers or [])],
            "teams": teams or [],
            "groups": [{"id": "topics", "title": "This month"}],
        }

    def _doc(self, object_id: str, name: str, markdown: str | None) -> None:
        self._board(object_id, name, "private", kind="document")
        self.texts[object_id] = {
            "id": f"9{object_id}",
            "object_id": object_id,
            "name": name,
            "url": f"https://team.monday.com/docs/{object_id}",
            "updated_at": iso(self.early()),
            "markdown": markdown,
        }

    @staticmethod
    def _value(column: str, title: str, kind: str, text: str | None, **more: Any) -> dict[str, Any]:
        head = {"id": column, "title": title, "type": kind}
        return {"id": column, "type": kind, "text": text, "column": head, **more}

    def _item(self, board_id: str, name: str, text: str, when: datetime | None = None) -> str:
        item_id = self._id()
        self.items[item_id] = {
            "id": item_id,
            "name": name,
            "state": "active",
            "url": f"https://team.monday.com/boards/{board_id}/pulses/{item_id}",
            "updated_at": iso(when or self.early()),
            "board": board_id,
            "group": {"id": "topics", "title": "This month"},
            "column_values": [
                self._value("long_text", "Note", "long_text", text),
                self._value("status", "Status", "status", "Working on it"),
            ],
            "subitems": [],
            "updates": [],
            "assets": [],
        }
        return item_id

    def _file(self, item_id: str, name: str, text: str, size: int | None = None) -> str:
        asset_id = self._id()
        self.bytes[asset_id] = text.encode()
        self.assets[asset_id] = {
            "id": asset_id,
            "name": name,
            "file_size": len(text.encode()) if size is None else size,
            "created_at": iso(self.now),
            "url": f"https://team.monday.com/protected_static/{asset_id}",
            "public_url": f"https://{FILES}/{asset_id}/file.{self.name}.txt?X-Amz-Signature=1",
        }
        self.items[item_id]["assets"].append(asset_id)
        return asset_id

    def comment(self, item_id: str, text: str, when: datetime) -> dict[str, Any]:
        update = {
            "id": self._id(),
            "item_id": item_id,
            "text_body": text,
            "created_at": iso(when),
            "updated_at": iso(when),
            "creator": {"name": "ben"},
            "assets": [],
            "replies": [],
        }
        self.items[item_id]["updates"].insert(0, update)
        return update

    def _readers(self, board_id: str) -> Any:
        board = self.boards[board_id]
        if board["board_kind"] == "public" and board["workspace_id"] is None:
            return frozenset(self.person(name) for one, name in PEOPLE.items() if one != GUEST)
        ids = {*board["owners"], *board["subscribers"]}
        if board["teams"]:
            ids |= set(self.team)
        if board["workspace_id"]:
            ids |= {"13", *self.team}
        return frozenset(self.person(PEOPLE[one]) for one in ids)

    def expect(self) -> None:
        """What Rudix must hold, worked out from the data."""
        self.expected = {}
        for item_id, item in self.items.items():
            board_id = item["board"]
            if board_id not in self.settings["board_ids"] or item["state"] != "active":
                continue
            readers = self._readers(board_id)
            spoken = [entry for one in item["updates"] for entry in (one, *one["replies"])]
            values = [v["text"] for v in item["column_values"] if v["type"] != "mirror"]
            parts = [item["name"], self.boards[board_id]["name"], *filter(None, values)]
            parts += [sub["name"] for sub in item["subitems"] or []]
            parts += [entry["text_body"] for entry in spoken]
            self.expected[f"item:{item_id}"] = Expect(item["name"], readers, text=tuple(parts))
            for asset_id in item["assets"]:
                asset, content = self.assets[asset_id], self.bytes[asset_id]
                if asset["name"].endswith(".txt") and asset["file_size"] == len(content) > 0:
                    known = content if asset["public_url"] else None
                    self.expected[f"file:{asset_id}"] = Expect(
                        asset["name"], readers, content=known
                    )
        for object_id, doc in self.texts.items():
            text = tuple((doc["markdown"] or "").split("\n")[:2]) if doc["markdown"] else ()
            self.expected[f"doc:{object_id}"] = Expect(
                doc["name"], self._readers(object_id), text=text
            )

    def log(self, board_id: str, event: str, item_id: str) -> None:
        data = json.dumps({"board_id": int(board_id), "pulse_id": int(item_id)})
        self.logs.append((self.now, board_id, event, data))

    def _touch(self, item_id: str) -> None:
        self.items[item_id]["updated_at"] = iso(self.tick())

    def add_item(self, title: str, text: str) -> str:
        item_id = self._item(ROADMAP, title, text, self.tick())
        self.log(ROADMAP, "create_pulse", item_id)
        self.expect()
        return f"item:{item_id}"

    def edit(self) -> None:
        """A column, a new comment, a reply to an old one, and a doc."""
        self.items[self.first]["column_values"][0]["text"] = self.own("In June")
        self._touch(self.first)
        self.comment(self.third, self.own("Good work"), self.tick())
        self.reply(self.items[self.contract]["updates"][0], self.own("Thank you"))
        self.texts[CONCEPT]["markdown"] = f"# Idea\n{self.own('sell better')}"
        self.texts[CONCEPT]["updated_at"] = iso(self.tick())
        self.expect()

    def reply(self, update: dict[str, Any], text: str) -> None:
        when = iso(self.tick())
        reply = {"id": self._id(), "text_body": text, "created_at": when}
        update["replies"].append({**reply, "creator": {"name": "ann"}, "assets": []})

    def rename(self) -> None:
        self.items[self.first]["name"] = self.own("Big launch")
        self._touch(self.first)
        self.boards[DEALS]["name"] = self.own("Customers")
        self.expect()

    def move(self) -> None:
        """One item to a board with other readers, one to a board that is not chosen."""
        for item_id, target in ((self.second, DEALS), (self.third, SECRET)):
            self.items[item_id]["board"] = target
            self._touch(item_id)
            self.log(ROADMAP, "move_pulse_from_board", item_id)
        self.expect()

    def delete(self) -> None:
        self.items[self.second]["state"] = "deleted"
        self.tick()
        self.log(ROADMAP, "delete_pulse", self.second)
        self.expect()

    def access_lost(self) -> None:
        self.boards[DEALS]["subscribers"].remove("12")
        self.expect()

    def add_sparse(self) -> None:
        item = self.items[self._item(ROADMAP, "Sparse", "almost nothing")]
        item.update(updated_at=None, group=None, subitems=None)
        item["column_values"][1]["text"] = None
        self.comment(item["id"], "from somebody", self.early())["creator"] = None
        self.expect()

    def add_odd(self) -> None:
        self._file(self.first, "Huge.txt", "small in truth", size=10**12)
        self._file(self.first, "Empty.txt", "")
        self._file(self.first, "Photo.png", "an image")
        broken = self._file(self.first, "Broken.txt", "cannot be read")
        self.assets[broken]["public_url"] = None
        self._doc("2002", "Unreadable doc", None)
        files = [{"__typename": "FileDocValue", "object_id": "2002"}]
        self.items[self.first]["column_values"].append(
            self._value("files", "Files", "file", "", __typename="FileValue") | {"files": files}
        )
        self.expect()

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def failed(status: int, code: str, **details: Any) -> Answer:
        extensions = {"code": code, "status_code": status, **details}
        body = {"errors": [{"message": "simulated", "extensions": extensions}], "data": None}
        wait = {"retry-after": str(details["retry_in_seconds"])} if status == 429 else {}
        return Answer(status, headers=wait, json=body)

    def rate_limited(self, seconds: int) -> Answer:
        return self.failed(429, "MINUTE_LIMIT_EXCEEDED", retry_in_seconds=seconds)

    def unauthorized(self) -> Answer:
        return self.failed(401, "UNAUTHENTICATED")

    def route_name(self, call: Call) -> str:
        """All questions go to one address; the name of the operation tells them apart."""
        if call.host == FILES:
            return "file"
        if call.host != "api.monday.com":
            return ""
        found = re.match(r"query (\w+)", (call.json or {}).get("query", ""))
        return found[1] if found else "unknown"

    @route("GET", "/{asset}/{name}", query=("X-Amz-Signature",), host=FILES)
    def _content(self, call: Call, asset: str, name: str) -> Answer:
        check("authorization" not in call.headers, "the address is signed, a token is refused")
        return Answer(200, content=self.bytes[asset])

    @route("POST", "/v2", host="api.monday.com")
    def _graphql(self, call: Call) -> Answer:
        check(call.headers.get("api-version") == "2026-10", "the version header is missing")
        check(set(call.json) == {"query", "variables"}, "unknown fields in the body")
        root = {
            "boards": self._boards,
            "items": self._items,
            "next_items_page": self._more_items,
            "docs": self._docs,
            "me": {**self._user("12"), "account": self.account},
            "replies": self._replies,
            "export_markdown_from_doc": self._markdown,
            "assets": lambda ids: [self.assets[one] for one in ids if one in self.assets],
            "teams": lambda ids: [
                {"id": one, "users": self._users(self.team)} for one in ids if one == TEAM
            ],
            "workspaces": self._workspaces,
            "users": self._account_users,
        }
        return Answer(200, json={"data": execute(call.json["query"], call.json["variables"], root)})

    def _user(self, user_id: str) -> dict[str, Any]:
        name = PEOPLE[user_id]
        known = {"id": user_id, "name": name, "email": self.person(name)}
        return {**known, "status": "ACTIVE", "is_email_confirmed": True}

    def _account_users(
        self, status: list[str], user_kind: dict[str, list[str]], limit: int, page: int
    ) -> list[dict[str, Any]]:
        check(status == ["ACTIVE"], "an unknown state")
        hidden = [GUEST] if "GUEST" in user_kind["not_in"] else []
        return _part([self._user(one) for one in PEOPLE if one not in hidden], limit, page)

    def _users(self, ids: list[str]) -> Any:
        def listed(limit: int, page: int) -> list[dict[str, Any]]:
            return _part([self._user(one) for one in ids], limit, page)

        return listed

    def _workspaces(self, ids: list[str]) -> list[dict[str, Any]]:
        workspace = {
            "id": CLOSED,
            "owners_subscribers": self._users([]),
            "users_subscribers": self._users(["13"]),
            "team_owners_subscribers": self._users([]),
            "teams_subscribers": lambda limit, page: _part([{"id": TEAM}], limit, page),
        }
        return [workspace] if CLOSED in ids else []

    def _boards(
        self, ids: list[str] | None = None, limit: int = 25, page: int = 1, **_: Any
    ) -> list[dict[str, Any]]:
        found = [board for one, board in self.boards.items() if ids is None or one in ids]
        return _part([self._board_answer(board) for board in found], limit, page)

    def _board_answer(self, board: dict[str, Any]) -> dict[str, Any]:
        board_id, workspace = board["id"], board["workspace_id"]
        items = [
            item
            for item in self.items.values()
            if item["board"] == board_id and item["state"] == "active"
        ]
        updates = [update for item in items for update in item["updates"]]
        updates.sort(key=lambda update: str(update["created_at"]), reverse=True)

        def items_page(limit: int, query_params: Any = None) -> dict[str, Any]:
            check(1 <= limit <= 500, "limit is at most 500")
            if query_params is None:
                self.snapshots[board_id] = items
                return self._cut(board_id, limit, None)
            order = [{"column_id": "__last_updated__", "direction": "desc"}]
            check(query_params == {"order_by": order}, "an unknown order")
            newest = sorted(items, key=lambda item: item["updated_at"] or "", reverse=True)
            return {"cursor": None, "items": [self._item_answer(i) for i in newest[:limit]]}

        def activity_logs(limit: int, **since: str) -> list[dict[str, str]]:
            check(limit <= 10_000, "limit is at most 10000")
            found = [
                log for log in self.logs if log[1] == board_id and iso(log[0]) >= since["from"]
            ]
            return [{"event": event, "data": data} for _, _, event, data in found[:limit]]

        return {
            **board,
            "url": f"https://team.monday.com/boards/{board_id}",
            "workspace": {"id": workspace, "kind": "closed", "name": "HR"} if workspace else None,
            "owners": [self._user(one) for one in board["owners"]],
            "subscribers": [self._user(one) for one in board["subscribers"]],
            "team_owners": [],
            "team_subscribers": lambda limit: [{"id": one} for one in board["teams"]],
            "columns": [{"id": "status", "title": "Status", "type": "status"}],
            "items_page": items_page,
            "updates": lambda limit, page=1: _part(updates, limit, page),
            "activity_logs": activity_logs,
        }

    def _cut(self, board_id: str, limit: int, token: str | None) -> dict[str, Any]:
        rows = self.snapshots[board_id]
        shown, following = self.paging.cut(board_id, rows, limit=limit, token=token, main=True)
        return {"cursor": following, "items": [self._item_answer(item) for item in shown]}

    def _more_items(self, cursor: str, limit: int) -> dict[str, Any]:
        listing = self.paging.handed.get(cursor, ("nowhere",))[0]
        check(listing in self.snapshots, "a paging token nobody handed out")
        return self._cut(listing, limit, cursor)

    def _item_answer(self, item: dict[str, Any]) -> dict[str, Any]:
        board = self.boards[item["board"]]
        return {
            **item,
            "board": {"id": board["id"], "name": board["name"]},
            "assets": [self.assets[one] for one in item["assets"]],
            "updates": lambda limit, page=1: _part(item["updates"], limit, page),
        }

    def _items(self, ids: list[str], limit: int = 25) -> list[dict[str, Any]]:
        check(len(ids) <= 100, "at most 100 ids")
        return [self._item_answer(self.items[one]) for one in ids if one in self.items]

    def _docs(self, object_ids: list[str], limit: int = 25) -> list[dict[str, Any]]:
        return [self.texts[one] for one in object_ids if one in self.texts][:limit]

    def _markdown(self, docId: str) -> dict[str, Any]:
        doc = next(doc for doc in self.texts.values() if doc["id"] == docId)
        return {"success": doc["markdown"] is not None, "markdown": doc["markdown"]}

    def _replies(self, board_ids: list[str], created_at_from: str, limit: int) -> list[Any]:
        check(limit <= 100, "limit is at most 100")
        return [
            reply
            for item in self.items.values()
            if item["board"] in board_ids
            for update in item["updates"]
            for reply in update["replies"]
            if reply["created_at"] >= created_at_from
        ][:limit]


def _part(rows: list[Any], limit: int, page: int) -> list[Any]:
    check(1 <= limit <= 1000 and page >= 1, "limit and page are positive")
    return rows[(page - 1) * limit : page * limit]


SIMULATION = Monday
