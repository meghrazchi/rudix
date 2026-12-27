"""A Figma team with folders, design files, a FigJam board, and comments."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_TEAM, _FOLDER, _INNER, _OTHER = "900", "910", "911", "920"
_NO_PAGING = "Figma sends each list in one answer, there are no pages"


class Figma(Service):
    key = "figma"
    docs = (
        "https://developers.figma.com/docs/rest-api/folders-endpoints/",
        "https://developers.figma.com/docs/rest-api/file-endpoints/",
        "https://developers.figma.com/docs/rest-api/file-node-types/",
        "https://developers.figma.com/docs/rest-api/comments-endpoints/",
        "https://developers.figma.com/docs/rest-api/rate-limits/",
        "https://developers.figma.com/docs/rest-api/errors/",
        "https://github.com/figma/rest-api-spec",
    )
    sign_in = SignIn(
        docs=(
            "https://developers.figma.com/docs/rest-api/oauth-apps/",
            "https://developers.figma.com/docs/rest-api/scopes/",
            "https://developers.figma.com/docs/rest-api/changelog/",
        ),
        authorize_url="https://www.figma.com/oauth",
        token_url="https://api.figma.com/v1/oauth/token",
        scopes=(
            "current_user:read",
            "file_comments:read",
            "file_content:read",
            "file_metadata:read",
            "folders:read",
        ),
        pkce=True,
        client_auth="basic",
        omits_refresh=True,
        expires_in=7_776_000,
        answer=lambda: {"user_id_string": "77"},
    )
    api_hosts = frozenset({"api.figma.com"})
    settings = {"sources": [f"team:{_TEAM}"]}
    pages = 6
    main_route = "folder_files"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "endless_pages": _NO_PAGING,
        "empty_page": _NO_PAGING,
        "repeated_item": _NO_PAGING,
        "revoke": "Figma documents no call that gives a token back",
    }

    def seed(self) -> None:
        self.folders: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.layers: dict[str, list[dict[str, Any]]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.hidden: set[str] = set()
        self.closed: set[str] = set()
        self.huge: set[str] = set()
        self.next_id = 0
        self._folder(_FOLDER, None, self.own("Product"))
        self._folder(_INNER, _FOLDER, self.own("Research"))
        self._folder(_OTHER, None, self.own("Marketing"))
        self.first = self._file(_FOLDER, self.own("Checkout"), self.own("Pay now"))
        self.second = self._file(_FOLDER, self.own("Login"), self.own("Forgot your password"))
        self.third = self._file(_FOLDER, self.own("Search"), self.own("No results"))
        self.board = self._file(_INNER, self.own("Interviews"), self.own("Wants less"), "figjam")
        self._comment(self.first, "olga", self.own("Is this button blue?"))
        self._comment(self.first, "vera", self.own("Yes it is"), reply=True)

    # -- data ------------------------------------------------------------------------

    def _folder(self, folder_id: str, parent: str | None, name: str) -> None:
        self.folders[folder_id] = {
            "id": folder_id,
            "name": name,
            "parent_folder_id": parent,
            "sharing_audience_control": "invite_only",
            "created_at": iso(self.early()),
        }
        self.expected[f"folder:{folder_id}"] = Expect(name, UNKNOWN)

    def _layers(self, text: str) -> list[dict[str, Any]]:
        box = {"x": 0, "y": 0, "width": 10, "height": 10}
        words = {"id": "2:2", "name": "Text", "type": "TEXT", "characters": text}
        frame = {"id": "2:1", "name": "Main frame", "type": "FRAME", "absoluteBoundingBox": box}
        return [
            {
                "id": "0:1",
                "name": "Page 1",
                "type": "CANVAS",
                "children": [{**frame, "children": [{**words, "absoluteBoundingBox": box}]}],
            }
        ]

    def _file(self, folder: str, name: str, text: str, editor: str = "figma") -> str:
        self.next_id += 1
        key = f"Key{self.name}{self.next_id:04d}"
        self.files[key] = {
            "key": key,
            "name": name,
            "thumbnail_url": "https://thumbnails.example.test/1.png",
            "last_modified": iso(self.early()),
            "folder": folder,
            "editor": editor,
        }
        self.layers[key] = self._layers(text)
        self.comments[key] = []
        self.expected[f"file:{key}"] = Expect(
            name, UNKNOWN, text=(name, "Page 1", "Main frame", text)
        )
        return key

    def _comment(self, key: str, who: str, text: str, *, reply: bool = False) -> None:
        self.next_id += 1
        known = self.comments[key]
        self.comments[key] = [
            {
                "id": str(1000 + self.next_id),
                "file_key": key,
                "client_meta": {"x": 1, "y": 2},
                "parent_id": known[-1]["id"] if reply else "",
                "user": {"id": who, "handle": who, "img_url": "https://img.example.test/1"},
                "created_at": iso(self.early()),
                "resolved_at": None,
                "message": text,
                "order_id": None if reply else "1",
                "reactions": [],
            },
            *known,
        ]
        self._expect_comments(key)

    def _expect_comments(self, key: str) -> None:
        name = self.files[key]["name"]
        texts = tuple(entry["message"] for entry in self.comments[key])
        if texts:
            self.expected[f"comments:{key}"] = Expect(f"Comments on {name}", UNKNOWN, text=texts)

    def add_item(self, title: str, text: str) -> str:
        key = self._file(_FOLDER, title, text)
        self.files[key]["last_modified"] = iso(self.tick())
        return f"file:{key}"

    def edit(self) -> None:
        """The text of a file, and a comment on another one that does not change itself."""
        text = self.own("Pay later")
        name = self.files[self.first]["name"]
        self.layers[self.first] = self._layers(text)
        self.files[self.first]["last_modified"] = iso(self.tick())
        self.expected[f"file:{self.first}"] = Expect(name, UNKNOWN, text=(name, text))
        self._comment(self.second, "gino", self.own("Please add a link"))

    def rename(self) -> None:
        name = self.own("Payment")
        old = self.expected[f"file:{self.first}"]
        self.files[self.first]["name"] = name
        self.expected[f"file:{self.first}"] = Expect(name, UNKNOWN, text=(name, *old.text[1:]))
        self._expect_comments(self.first)

    def move(self) -> None:
        """Into a subfolder, and another one out of the chosen team."""
        self.files[self.first]["folder"] = _INNER
        self.files[self.second]["folder"] = "999"
        del self.expected[f"file:{self.second}"]

    def delete(self) -> None:
        del self.files[self.first]
        del self.expected[f"file:{self.first}"]
        del self.expected[f"comments:{self.first}"]

    def access_lost(self) -> None:
        """The signed-in person may not see a file and a folder any more."""
        self.hidden |= {self.first, _INNER}
        for item in (f"file:{self.first}", f"comments:{self.first}"):
            del self.expected[item]
        for item in (f"folder:{_INNER}", f"file:{self.board}"):
            del self.expected[item]

    def add_sparse(self) -> None:
        key = self._file(_FOLDER, "Sparse", "almost nothing known")
        del self.files[key]["thumbnail_url"]
        self.layers[key][0]["children"][0]["children"][0].pop("absoluteBoundingBox")
        self._comment(key, "", "a comment by nobody")
        for name in ("client_meta", "parent_id", "order_id", "resolved_at", "reactions"):
            self.comments[key][0].pop(name)

    def add_odd(self) -> None:
        closed = self._file(_FOLDER, "Closed", "may be listed but not opened")
        self.closed.add(closed)
        self.expected[f"file:{closed}"] = Expect("Closed", UNKNOWN)
        self.huge.add(self._file(_FOLDER, "Huge", "read page by page"))
        empty = self._file(_FOLDER, "Empty", "")
        self.layers[empty] = []
        self.expected[f"file:{empty}"] = Expect("Empty", UNKNOWN, text=("Empty",))

    # -- API ---------------------------------------------------------------------------

    def unauthorized(self) -> Answer:
        """403 "The developer / OAuth token is invalid or expired", as every endpoint says."""
        return self._error(403, "simulated: token is not valid")

    def rate_limited(self, seconds: int) -> Answer:
        headers = {
            "retry-after": str(seconds),
            "x-figma-plan-tier": "pro",
            "x-figma-rate-limit-type": "high",
            "x-figma-upgrade-link": "https://www.figma.com/pricing",
        }
        return Answer(429, headers=headers, json={"status": 429, "err": "Rate limit exceeded"})

    @staticmethod
    def _error(status: int, text: str) -> Answer:
        return Answer(status, json={"status": status, "err": text})

    def _shown(self, parent: str | None) -> list[dict[str, Any]]:
        return [
            entry
            for entry in self.folders.values()
            if entry["parent_folder_id"] == parent and entry["id"] not in self.hidden
        ]

    @route("GET", "/v1/me")
    def _me(self, call: Call) -> Answer:
        return Answer(200, json={"id": "77", "handle": "olga", "img_url": "", "email": "x"})

    @route("GET", "/v2/teams/{team}/folders")
    def _team_folders(self, call: Call, team: str) -> Answer:
        if team != _TEAM:
            return self._error(404, "Not found")
        return Answer(200, json={"name": self.own("Design"), "folders": self._shown(None)})

    @route("GET", "/v2/folders/{folder}/folders")
    def _folder_folders(self, call: Call, folder: str) -> Answer:
        if folder not in self.folders or folder in self.hidden:
            return self._error(404, "Not found")
        name = self.folders[folder]["name"]
        return Answer(200, json={"name": name, "folders": self._shown(folder)})

    @route("GET", "/v2/folders/{folder}/files", optional=("branch_data",))
    def _folder_files(self, call: Call, folder: str) -> Answer:
        if folder not in self.folders or folder in self.hidden:
            return self._error(404, "Not found")
        fields = ("key", "name", "thumbnail_url", "last_modified")
        files = [
            {name: entry[name] for name in fields if name in entry}
            for entry in self.files.values()
            if entry["folder"] == folder and entry["key"] not in self.hidden
        ]
        return Answer(200, json={"name": self.folders[folder]["name"], "files": files})

    def _open(self, key: str) -> Answer | None:
        """Why a file cannot be opened."""
        if key not in self.files or key in self.hidden:
            return self._error(404, "Not found")
        return self._error(403, "Forbidden") if key in self.closed else None

    def _about(self, key: str) -> dict[str, Any]:
        entry = self.files[key]
        return {
            "name": entry["name"],
            "role": "viewer",
            "lastModified": entry["last_modified"],
            "editorType": entry["editor"],
            "thumbnailUrl": "https://thumbnails.example.test/1.png",
            "version": "100",
        }

    @route(
        "GET",
        "/v1/files/{key}",
        optional=("version", "ids", "depth", "geometry", "plugin_data", "branch_data"),
    )
    def _file_json(self, call: Call, key: str) -> Answer:
        if refused := self._open(key):
            return refused
        depth = call.query.get("depth")
        check(depth is None or int(depth) > 0, "depth is a positive integer")
        pages = self.layers[key]
        if depth == "1":
            pages = [{**page, "children": []} for page in pages]
        elif key in self.huge:
            return self._error(400, "Request too large. If applicable, filter by query params.")
        document = {"id": "0:0", "name": "Document", "type": "DOCUMENT", "children": pages}
        extra = {"components": {}, "componentSets": {}, "styles": {}, "schemaVersion": 0}
        return Answer(200, json={**self._about(key), "document": document, **extra})

    @route(
        "GET",
        "/v1/files/{key}/nodes",
        query=("ids",),
        optional=("version", "depth", "geometry", "plugin_data"),
    )
    def _nodes(self, call: Call, key: str) -> Answer:
        if refused := self._open(key):
            return refused
        pages = {page["id"]: page for page in self.layers[key]}
        nodes = {
            node: {"document": pages[node], "components": {}, "styles": {}}
            if node in pages
            else None
            for node in call.query["ids"].split(",")
        }
        return Answer(200, json={**self._about(key), "nodes": nodes})

    @route("GET", "/v1/files/{key}/meta")
    def _meta(self, call: Call, key: str) -> Answer:
        if refused := self._open(key):
            return refused
        entry = self.files[key]
        file = {
            "name": entry["name"],
            "last_touched_at": entry["last_modified"],
            "creator": {"id": "77", "handle": "olga", "img_url": ""},
            "editorType": entry["editor"],
            "link_access": "inherit",
        }
        return Answer(200, json={"file": file})

    @route("GET", "/v1/files/{key}/comments", optional=("as_md",))
    def _file_comments(self, call: Call, key: str) -> Answer:
        return self._open(key) or Answer(200, json={"comments": self.comments[key]})


SIMULATION = Figma
