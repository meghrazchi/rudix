"""A Notion workspace."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.graph import stable_id
from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developers.notion.com/reference"
# ``versioning`` keeps older versions working; this one still has databases with pages.
_VERSION = "2022-06-28"
_SORT = {"direction": "descending", "timestamp": "last_edited_time"}


def _text(value: str) -> list[dict[str, Any]]:
    return [{"type": "text", "plain_text": value, "text": {"content": value, "link": None}}]


def _error(status: int, code: str, **headers: str) -> Answer:
    body = {"object": "error", "status": status, "code": code, "message": "simulated"}
    return Answer(status, json=body, headers=headers)


class Notion(Service):
    key = "notion"
    docs = (
        f"{_DOCS}/post-search",
        f"{_DOCS}/search-optimizations-and-limitations",
        f"{_DOCS}/get-block-children",
        f"{_DOCS}/list-comments",
        f"{_DOCS}/retrieve-a-page",
        f"{_DOCS}/retrieve-a-block",
        f"{_DOCS}/post-database-query",
        f"{_DOCS}/versioning",
        f"{_DOCS}/request-limits",
        "https://developers.notion.com/page/changelog",
    )
    sign_in = SignIn(
        docs=(
            "https://developers.notion.com/guides/get-started/authorization",
            f"{_DOCS}/create-a-token",
            f"{_DOCS}/revoke-token",
        ),
        authorize_url="https://api.notion.com/v1/oauth/authorize",
        token_url="https://api.notion.com/v1/oauth/token",
        scopes=(),
        authorize_extra={"owner": "user"},
        client_auth="basic",
        body="json",
        headers={"Notion-Version": "2026-12-01"},
        rotates=True,
        expires_in=None,
        revoke=Revoke(
            "POST",
            "https://api.notion.com/v1/oauth/revoke",
            "basic_json",
            json_field="token",
            gives_back=("access",),
        ),
        answer=lambda: {"bot_id": "b1", "workspace_id": "w1", "owner": {"type": "workspace"}},
        keeps={"workspace_id": "w1"},
    )
    api_hosts = frozenset({"api.notion.com"})
    pages = 6
    main_route = "search"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "delete": Arrives.next,
        "move": Arrives.next,
    }
    unsupported = {
        "access_lost": "Notion does not say who may open a page",
    }

    def seed(self) -> None:
        self.entries: dict[str, dict[str, Any]] = {}
        self.blocks: dict[str, list[dict[str, Any]]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        # Search is documented to leave out entries that are shared all the same.
        self.left_out: set[str] = set()
        self.seeded = False
        self.first = self._page("Handbook", self.own("How we work"))
        self.top: dict[str, Any] = {"type": "page_id", "page_id": self.first}
        self.second = self._page("Holidays", self.own("Thirty days"), self.top)
        # In a column of the first page, not directly on it.
        column = self._block("column", self.own("column"), parent=self.top)
        self.blocks[self.first].append(column)
        self._page("Empty", "", {"type": "block_id", "block_id": column["id"]})
        self.elsewhere = self._page("Private notes", self.own("not chosen"), chosen=False)
        away = {"type": "page_id", "page_id": self.elsewhere}
        self._page("Below private notes", self.own("not chosen either"), away, chosen=False)
        table = self._database("Customers")
        self.settings = {
            "page_ids": [f"page:{self.first}", f"database:{table}"],
            "include_comments": True,
        }
        self._page("Acme", self.own("Pays late"), {"type": "database_id", "database_id": table})
        long = self._page("Minutes", self.own("line 0"), self.top)
        self.blocks[long] = [
            self._block("paragraph", self.own(f"line {number}")) for number in range(130)
        ]
        inside = self._block("bulleted_list_item", self.own("a nested thought"))
        toggle = self._block("toggle", self.own("open me"), has_children=True)
        self.blocks[toggle["id"]] = [inside]
        self.blocks[long].append(toggle)
        texts = (self.own("line 0"), self.own("line 129"), self.own("a nested thought"))
        self.expected[long] = Expect("Minutes", UNKNOWN, texts)
        self._comment(self.first, self.own("Very helpful"))
        self._comment(self.first, self.own("One question"))
        self.seeded = True

    # -- data ------------------------------------------------------------------------

    def _entry(self, kind: str, parent: dict[str, Any] | None) -> dict[str, Any]:
        entry_id = stable_id(self.name, kind, str(len(self.entries)))
        moment = millis(self.tick() if self.seeded else self.early())
        person = {"object": "user", "id": stable_id(self.name, "olga")}
        entry = {
            "object": kind,
            "id": entry_id,
            "created_time": moment,
            "last_edited_time": moment,
            "created_by": person,
            "last_edited_by": person,
            "parent": parent or {"type": "workspace", "workspace": True},
            "archived": False,
            "in_trash": False,
            "url": f"https://app.notion.com/p/{entry_id.replace('-', '')}",
        }
        self.entries[entry_id] = entry
        return entry

    def _page(
        self,
        title: str,
        text: str,
        parent: dict[str, Any] | None = None,
        *,
        chosen: bool = True,
    ) -> str:
        entry = self._entry("page", parent)
        entry["properties"] = {"Name": {"id": "title", "type": "title", "title": _text(title)}}
        page: str = entry["id"]
        self.blocks[page] = [self._block("paragraph", text)] if text else []
        content = text.encode() if text else None
        if chosen:
            self.expected[page] = Expect(title, UNKNOWN, content=content)
        return page

    def _database(self, title: str, parent: dict[str, Any] | None = None) -> str:
        entry = self._entry("database", parent)
        entry.update(title=_text(title), properties={"Name": {"type": "title", "title": {}}})
        self.expected[entry["id"]] = Expect(title, UNKNOWN)
        return str(entry["id"])

    def _block(self, kind: str, text: str, **more: Any) -> dict[str, Any]:
        number = sum(len(blocks) for blocks in self.blocks.values()) + len(self.blocks)
        block_id = stable_id(self.name, "block", text, str(number))
        block = {"object": "block", "id": block_id, "type": kind, "has_children": False}
        return {**block, kind: {"rich_text": _text(text)}, **more}

    def _comment(self, page: str, text: str) -> None:
        comment_id = stable_id(self.name, "comment", text)
        self.comments.setdefault(page, []).append(
            {
                "object": "comment",
                "id": comment_id,
                "parent": {"type": "page_id", "page_id": page},
                "created_time": self.entries[page]["created_time"],
                "last_edited_time": self.entries[page]["created_time"],
                "created_by": {"object": "user", "id": "u1"},
                "rich_text": _text(text),
            }
        )
        # The sync engine makes no document of a comment: only its title can be found.
        self.expected[f"comment:{comment_id}"] = Expect(f"Comment: {text}", UNKNOWN)

    def _change(self, page: str) -> None:
        self.entries[page]["last_edited_time"] = millis(self.tick())

    def add_item(self, title: str, text: str) -> str:
        return self._page(title, text, self.top)

    def edit(self) -> None:
        for number, page in enumerate((self.first, self.second)):
            text = self.own(f"Version two of {number}")
            columns = [block for block in self.blocks[page] if block["type"] == "column"]
            self.blocks[page] = [self._block("paragraph", text), *columns]
            self._change(page)
            self.expected[page] = Expect(self.expected[page].title, UNKNOWN, (text,))

    def rename(self) -> None:
        title = self.own("Guide")
        self.entries[self.first]["properties"]["Name"]["title"] = _text(title)
        self._change(self.first)
        self.expected[self.first] = Expect(title, UNKNOWN, (self.own("How we work"),))

    def delete(self) -> None:
        self.entries[self.second].update(archived=True, in_trash=True)
        self._change(self.second)
        del self.expected[self.second]

    def move(self) -> None:
        self.entries[self.second]["parent"] = {"type": "page_id", "page_id": self.elsewhere}
        self._change(self.second)
        del self.expected[self.second]

    def add_sparse(self) -> None:
        page = self._page("Bare", self.own("Only blocks"), self.top)
        for name in ("url", "created_by", "last_edited_by"):
            del self.entries[page][name]

    def add_odd(self) -> None:
        nameless = self._page("", self.own("without a title"), self.top)
        self.expected[nameless] = Expect(nameless, UNKNOWN, (self.own("without a title"),))
        gone = self._page("Gone", "", self.top)
        del self.blocks[gone]
        strange = self._page("Strange", self.own("readable part"), self.top)
        unknown = {"object": "block", "id": stable_id("x"), "type": "unsupported"}
        unknown |= {"has_children": False, "unsupported": {}}
        self.blocks[strange].insert(0, unknown)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return _error(429, "rate_limited", **{"Retry-After": str(seconds)})

    def unauthorized(self) -> Answer:
        return _error(401, "unauthorized")

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.headers.get("notion-version") == _VERSION, "the version header is missing")

    def _list(
        self, listing: str, rows: list[Any], asked: dict[str, Any], *, main: bool = False
    ) -> Answer:
        size = int(asked.get("page_size", 100))
        check(1 <= size <= 100, "page_size is between 1 and 100")
        page, following = self.paging.cut(
            listing, rows, limit=size, token=asked.get("start_cursor"), main=main
        )
        body = {"object": "list", "results": page, "has_more": following is not None}
        return Answer(200, json={**body, "next_cursor": following})

    @route("POST", "/v1/search")
    def _search(self, call: Call) -> Answer:
        body = call.json or {}
        check(
            set(body) <= {"query", "filter", "sort", "start_cursor", "page_size"},
            "an unknown field of a search",
        )
        check(body.get("sort") in (None, _SORT), "an unknown order")
        chosen = body.get("filter")
        check(chosen in (None, {"in_trash": True}), "an unknown filter")
        rows = [
            entry
            for entry in self.entries.values()
            if entry["in_trash"] == bool(chosen) and entry["id"] not in self.left_out
        ]
        query = str(body.get("query") or "").casefold()
        rows = [entry for entry in rows if query in self._title_of(entry).casefold()]
        rows.sort(key=lambda entry: str(entry["last_edited_time"]), reverse=True)
        return self._list(f"search {chosen}", rows, body, main=not chosen)

    @staticmethod
    def _title_of(entry: dict[str, Any]) -> str:
        words = entry.get("title") or entry["properties"]["Name"]["title"]
        return "".join(word["plain_text"] for word in words)

    def _read_entry(self, kind: str, entry_id: str) -> Answer:
        entry = self.entries.get(entry_id)
        if entry is None or entry["object"] != kind:
            return _error(404, "object_not_found")
        return Answer(200, json=entry)

    @route("GET", "/v1/pages/{page}")
    def _get_page(self, call: Call, page: str) -> Answer:
        return self._read_entry("page", page)

    @route("GET", "/v1/databases/{database}")
    def _get_database(self, call: Call, database: str) -> Answer:
        return self._read_entry("database", database)

    @route("POST", "/v1/databases/{database}/query")
    def _query(self, call: Call, database: str) -> Answer:
        body = call.json or {}
        check(set(body) <= {"start_cursor", "page_size"}, "an unknown field of a query")
        if self.entries.get(database, {}).get("object") != "database":
            return _error(404, "object_not_found")
        rows = [
            entry
            for entry in self.entries.values()
            if entry.get("parent", {}).get("database_id") == database and not entry["in_trash"]
        ]
        return self._list(f"query {database}", rows, body)

    @route("GET", "/v1/blocks/{block}")
    def _get_block(self, call: Call, block: str) -> Answer:
        for blocks in self.blocks.values():
            for entry in blocks:
                if entry["id"] == block:
                    return Answer(200, json=entry)
        return _error(404, "object_not_found")

    @route("GET", "/v1/blocks/{block}/children", optional=("start_cursor", "page_size"))
    def _children(self, call: Call, block: str) -> Answer:
        if block not in self.blocks:
            return _error(404, "object_not_found")
        return self._list(f"blocks {block}", self.blocks[block], call.query)

    @route("GET", "/v1/comments", query=("block_id",), optional=("start_cursor", "page_size"))
    def _comments(self, call: Call) -> Answer:
        page = call.query["block_id"]
        return self._list(f"comments {page}", self.comments.get(page, []), call.query)


SIMULATION = Notion
