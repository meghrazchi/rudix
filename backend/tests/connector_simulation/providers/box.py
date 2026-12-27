"""A Box account."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_FIELDS = {
    *("type", "id", "name", "sha1", "size", "etag", "modified_at", "owned_by", "item_status"),
    *("has_collaborations", "file_version", "path_collection"),
}
_CHOSEN, _INNER = "1000", "1001"


class Box(Service):
    key = "box"
    docs = (
        "https://developer.box.com/reference/get-folders-id-items",
        "https://developer.box.com/reference/get-events",
        "https://developer.box.com/reference/get-folders-id-collaborations",
        "https://developer.box.com/reference/get-files-id-content",
        "https://developer.box.com/reference/get-groups-id-memberships",
        "https://developer.box.com/guides/api-calls/permissions-and-errors/rate-limits",
    )
    sign_in = SignIn(
        docs=(
            "https://developer.box.com/reference/get-authorize",
            "https://developer.box.com/reference/post-oauth2-token--refresh",
        ),
        authorize_url="https://account.box.com/api/oauth2/authorize",
        token_url="https://api.box.com/oauth2/token",
        scopes=("root_readonly",),
        rotates=True,
        revoke=Revoke("POST", "https://api.box.com/oauth2/revoke", "form"),
        answer=lambda: {"restricted_to": []},
    )
    api_hosts = frozenset({"api.box.com"})
    file_hosts = frozenset({"dl.boxcloud.com"})
    settings = {"folder_ids": [_CHOSEN]}
    pages = 4
    main_route = "items"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.second,
    }

    def seed(self) -> None:
        self.folders: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        self.events: list[dict[str, Any]] = []
        self.broken: set[str] = set()
        self.tickets: dict[str, str] = {}
        self.next_id = 5000
        self.shares: dict[str, list[dict[str, Any]]] = {
            _CHOSEN: [self._share(self._user("vera"))],
            _INNER: [self._share({"type": "group", "id": "700", "name": "Team"})],
        }
        self._folder(_CHOSEN, "0", self.own("Handbook"))
        self._folder(_INNER, _CHOSEN, self.own("Travel"))
        self._folder("2000", "0", "Not chosen")
        open_ = frozenset({self.person("olga"), self.person("vera")})
        self.readers = {_CHOSEN: open_, _INNER: open_ | {self.person("gino")}}
        for folder in (_CHOSEN, _INNER):
            title = self.folders[folder]["name"]
            self.expected[f"folder:{folder}"] = Expect(title, self.readers[folder])
        self.first = self._file(_CHOSEN, "Holidays.txt", self.own("30 days"))
        self.second = self._file(_CHOSEN, "Sick leave.txt", self.own("Call before nine"))
        self.third = self._file(_INNER, "Hotels.txt", self.own("Up to 150"))
        self._file("2000", "Secret.txt", "not chosen")
        self._file(_CHOSEN, "Photo.png", "an image")

    # -- data ------------------------------------------------------------------------

    def _user(self, name: str) -> dict[str, Any]:
        number = str(100 + sum(name.encode()))
        return {"type": "user", "id": number, "name": name, "login": self.person(name)}

    @staticmethod
    def _share(who: dict[str, Any]) -> dict[str, Any]:
        return {"accessible_by": who, "role": "viewer", "status": "accepted", "expires_at": None}

    def _folder(self, folder_id: str, parent: str, name: str) -> None:
        self.folders[folder_id] = {
            "type": "folder",
            "id": folder_id,
            "etag": "0",
            "name": name,
            "parent": parent,
            "modified_at": iso(self.early()),
            "owned_by": self._user("olga"),
            "item_status": "active",
        }

    def _file(self, parent: str, name: str, text: str, *, size: int | None = None) -> str:
        self.next_id += 1
        file_id = str(self.next_id)
        self.bytes[file_id] = text.encode()
        self.files[file_id] = {
            "type": "file",
            "id": file_id,
            "etag": "0",
            "name": name,
            "parent": parent,
            "sha1": f"sha-{abs(hash(text))}",
            "size": len(text.encode()) if size is None else size,
            "modified_at": iso(self.tick() if self.events else self.early()),
            "owned_by": self._user("olga"),
            "item_status": "active",
            "has_collaborations": False,
            "file_version": {"type": "file_version", "id": f"9{file_id}"},
        }
        if parent in self.readers and name.endswith(".txt") and size is None:
            self.expected[f"file:{file_id}"] = Expect(
                name, self.readers[parent], content=text.encode()
            )
        return file_id

    def _event(self, name: str, kind: str, item_id: str) -> None:
        entry = (self.files if kind == "file" else self.folders).get(item_id, {})
        self.events.append(
            {
                "type": "event",
                "event_id": f"event-{len(self.events)}",
                "event_type": name,
                "source": {"type": kind, "id": item_id, "name": entry.get("name")},
            }
        )

    def add_item(self, title: str, text: str) -> str:
        file_id = self._file(_CHOSEN, f"{title}.txt", text)
        self._event("ITEM_UPLOAD", "file", file_id)
        return f"file:{file_id}"

    def edit(self) -> None:
        text = self.own("28 days from now on").encode()
        self.bytes[self.first] = text
        self.files[self.first].update(sha1="sha-new", size=len(text), modified_at=iso(self.tick()))
        self.expected[f"file:{self.first}"] = Expect(
            "Holidays.txt", self.readers[_CHOSEN], content=text
        )
        self._event("ITEM_MODIFY", "file", self.first)

    def rename(self) -> None:
        self.files[self.first]["name"] = "Vacation.txt"
        old = self.expected[f"file:{self.first}"]
        self.expected[f"file:{self.first}"] = Expect(
            "Vacation.txt", old.readers, content=old.content
        )
        self._event("ITEM_RENAME", "file", self.first)

    def move(self) -> None:
        """Into a folder that more people can read, and another one out of the chosen folder."""
        self.files[self.first]["parent"] = _INNER
        old = self.expected[f"file:{self.first}"]
        self.expected[f"file:{self.first}"] = Expect(
            old.title, self.readers[_INNER], content=old.content
        )
        self._event("ITEM_MOVE", "file", self.first)
        self.files[self.second]["parent"] = "2000"
        del self.expected[f"file:{self.second}"]
        self._event("ITEM_MOVE", "file", self.second)

    def delete(self) -> None:
        self.files[self.second]["item_status"] = "trashed"
        del self.expected[f"file:{self.second}"]
        self._event("ITEM_TRASH", "file", self.second)

    def access_lost(self) -> None:
        self.shares[_CHOSEN] = []
        for item_id, want in self.expected.items():
            readers = frozenset(want.readers) - {self.person("vera")}
            self.expected[item_id] = Expect(want.title, readers, want.text, want.content)
        self._event("COLLAB_REMOVE_COLLABORATOR", "folder", _CHOSEN)

    def add_sparse(self) -> None:
        file_id = self._file(_CHOSEN, "Sparse.txt", "almost nothing known")
        for name in ("modified_at", "sha1", "file_version", "has_collaborations"):
            self.files[file_id][name] = None
        self._event("ITEM_UPLOAD", "file", file_id)

    def add_odd(self) -> None:
        self._file(_CHOSEN, "Huge.txt", "small in truth", size=10**12)
        self._file(_CHOSEN, "Empty.txt", "", size=0)
        broken = self._file(_CHOSEN, "Broken.txt", "cannot be downloaded")
        self.broken.add(broken)
        self.expected[f"file:{broken}"] = Expect("Broken.txt", self.readers[_CHOSEN])

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        body = {"type": "error", "status": 429, "code": "rate_limit_exceeded"}
        return Answer(429, headers={"retry-after": str(seconds)}, json=body)

    def _shown(self, entry: dict[str, Any], fields: str) -> dict[str, Any]:
        wanted = set(fields.split(","))
        check(wanted <= _FIELDS, f"unknown fields {sorted(wanted - _FIELDS)}")
        chain: list[dict[str, Any]] = []
        parent = entry["parent"]
        while parent != "0":
            chain.insert(0, {"type": "folder", "id": parent})
            parent = self.folders[parent]["parent"]
        path = {"total_count": len(chain) + 1, "entries": [{"type": "folder", "id": "0"}, *chain]}
        full = {**entry, "path_collection": path}
        return {name: full[name] for name in {"type", "id", "etag", *wanted} if name in full}

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"type": "error", "status": 404, "code": "not_found"})

    def _marker_page(self, call: Call, listing: str, rows: list[Any], main: bool) -> Answer:
        limit = int(call.query.get("limit", "100"))
        check(0 < limit <= 1000, "limit is at most 1000")
        check(call.query.get("usemarker") == "true", "marker paging needs usemarker=true")
        entries, following = self.paging.cut(
            listing, rows, limit=limit, token=call.query.get("marker"), main=main
        )
        return Answer(200, json={"entries": entries, "limit": limit, "next_marker": following})

    @route(
        "GET",
        "/2.0/folders/{folder}/items",
        query=("fields", "limit", "usemarker"),
        optional=("marker",),
    )
    def _items(self, call: Call, folder: str) -> Answer:
        if folder != "0" and folder not in self.folders:
            return self._missing()
        rows = [
            self._shown(entry, call.query["fields"])
            for entry in [*self.folders.values(), *self.files.values()]
            if entry["parent"] == folder and entry["item_status"] == "active"
        ]
        return self._marker_page(call, f"items-{folder}", rows, main=folder == _CHOSEN)

    @route("GET", "/2.0/folders/{folder}", query=("fields",))
    def _one_folder(self, call: Call, folder: str) -> Answer:
        if folder not in self.folders:
            return self._missing()
        return Answer(200, json=self._shown(self.folders[folder], call.query["fields"]))

    @route("GET", "/2.0/files/{file}", query=("fields",))
    def _one_file(self, call: Call, file: str) -> Answer:
        entry = self.files.get(file)
        if entry is None or entry["item_status"] == "trashed":
            return self._missing()
        return Answer(200, json=self._shown(entry, call.query["fields"]))

    @route(
        "GET",
        "/2.0/folders/{folder}/collaborations",
        query=("fields", "limit", "usemarker"),
        optional=("marker",),
    )
    def _collaborations(self, call: Call, folder: str) -> Answer:
        return self._marker_page(call, f"shares-{folder}", self.shares.get(folder, []), False)

    @route(
        "GET",
        "/2.0/files/{file}/collaborations",
        query=("fields", "limit", "usemarker"),
        optional=("marker",),
    )
    def _file_collaborations(self, call: Call, file: str) -> Answer:
        return self._marker_page(call, f"file-shares-{file}", [], False)

    @route("GET", "/2.0/groups/{group}/memberships", query=("limit", "offset"))
    def _members(self, call: Call, group: str) -> Answer:
        check(group == "700", "an unknown group")
        limit, offset = int(call.query["limit"]), int(call.query["offset"])
        check(limit <= 1000, "limit is at most 1000")
        rows = [{"type": "group_membership", "role": "member", "user": self._user("gino")}]
        shown, _ = self.paging.numbered("members", rows, limit=limit, start=offset)
        return Answer(
            200, json={"entries": shown, "limit": limit, "offset": offset, "total_count": 1}
        )

    @route("GET", "/2.0/events", query=("stream_type", "stream_position"), optional=("limit",))
    def _event_stream(self, call: Call) -> Answer:
        check(call.query["stream_type"] in {"all", "changes", "sync"}, "stream_type is unknown")
        check(int(call.query.get("limit", "100")) <= 500, "limit is at most 500")
        position = call.query["stream_position"]
        start = len(self.events) if position == "now" else int(position) - 1_000
        check(0 <= start <= len(self.events), "a stream position nobody handed out")
        entries = self.events[start : start + 2]
        return Answer(
            200,
            json={
                "chunk_size": len(entries),
                "next_stream_position": 1_000 + start + len(entries),
                "entries": entries,
            },
        )

    @route("GET", "/2.0/files/{file}/content")
    def _content(self, call: Call, file: str) -> Answer:
        if file in self.broken:
            return Answer(403, json={"type": "error", "status": 403, "code": "forbidden"})
        ticket = f"ticket.{self.name}.{file}"
        self.tickets[ticket] = file
        return Answer(302, headers={"location": f"https://dl.boxcloud.com/d/1/{ticket}/download"})

    @route("GET", "/d/1/{ticket}/download", host="dl.boxcloud.com")
    def _download(self, call: Call, ticket: str) -> Answer:
        check(ticket in self.tickets, "a download address nobody handed out")
        return Answer(200, content=self.bytes[self.tickets[ticket]])


SIMULATION = Box
