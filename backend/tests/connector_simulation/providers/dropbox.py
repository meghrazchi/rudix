"""A personal Dropbox."""
# ruff: noqa: RUF012

from __future__ import annotations

import json
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_SPEC = "https://github.com/dropbox/dropbox-api-spec/blob/main"
_DOCS, _SHARED, _OTHER = "id:docs", "id:shared", "id:other"
_SHARE = "84528192421"
_LIST_FIELDS = {
    *("path", "recursive", "include_deleted", "include_has_explicit_shared_members"),
    *("include_mounted_folders", "limit", "shared_link", "include_property_groups"),
    *("include_non_downloadable_files", "include_restorable_info"),
}


class Dropbox(Service):
    key = "dropbox"
    docs = (
        f"{_SPEC}/files.stone",
        f"{_SPEC}/sharing.stone",
        f"{_SPEC}/users.stone",
        f"{_SPEC}/auth.stone",
    )
    sign_in = SignIn(
        docs=("https://docs.dropboxapi.com/dropbox-api/docs/oauth",),
        authorize_url="https://www.dropbox.com/oauth2/authorize",
        token_url="https://api.dropboxapi.com/oauth2/token",
        scopes=(
            "account_info.read",
            "files.metadata.read",
            "files.content.read",
            "sharing.read",
        ),
        authorize_extra={"token_access_type": "offline"},
        refresh_extra=("scope",),
        omits_refresh=True,
        expires_in=14400,
        revoke=Revoke(
            "POST",
            "https://api.dropboxapi.com/2/auth/token/revoke",
            "bearer",
            gives_back=("access",),
        ),
        answer=lambda: {"account_id": "dbid:olga"},
    )
    api_hosts = frozenset({"api.dropboxapi.com", "content.dropboxapi.com"})
    settings = {"folders": [_DOCS]}
    pages = 4
    main_route = "list_folder"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        # Dropbox names only the path of what left; a full pass finds out what it was.
        "move": Arrives.second,
        "delete": Arrives.second,
        "access_lost": Arrives.next,
    }

    def seed(self) -> None:
        self.entries: dict[str, dict[str, Any]] = {}
        self.parents: dict[str, str] = {}
        self.bytes: dict[str, bytes] = {}
        self.journal: list[dict[str, Any]] = []
        # A cursor of the end of a listing: place in the journal.
        self.ends: dict[str, int] = {}
        self.broken: set[str] = set()
        self.members = {_SHARE: ["olga", "vera"]}
        self.own_members: dict[str, list[str]] = {}
        self.only_me = frozenset({self.person("olga")})
        self.both = self.only_me | {self.person("vera")}
        self._folder(_DOCS, "", self.own("Docs"))
        self._folder(_SHARED, _DOCS, self.own("Shared"), {"shared_folder_id": _SHARE})
        self._folder(_OTHER, "", "Other")
        self.expected = {
            _DOCS: Expect(self.own("Docs"), self.only_me),
            _SHARED: Expect(self.own("Shared"), self.both),
        }
        self.first = self._file(_DOCS, "Holidays.txt", self.own("30 days"))
        self.second = self._file(_SHARED, "Sick leave.txt", self.own("Call before nine"))
        guest = self._file(_DOCS, "For Gino.txt", self.own("Dear Gino"))
        self.own_members[guest] = ["gino"]
        self.entries[guest]["has_explicit_shared_members"] = True
        want = self.expected[guest]
        self.expected[guest] = Expect(
            want.title, self.only_me | {self.person("gino")}, content=want.content
        )
        self._file(_DOCS, "Photo.png", "an image")
        self._file(_OTHER, "Secret.txt", "not chosen")

    # -- data ------------------------------------------------------------------------

    def _path(self, parent: str, name: str) -> str:
        above = self.entries[parent]["path_display"] if parent else ""
        return f"{above}/{name}"

    def _folder(
        self, folder_id: str, parent: str, name: str, sharing: dict[str, Any] | None = None
    ) -> None:
        path = self._path(parent, name)
        self.parents[folder_id] = parent
        self.entries[folder_id] = {
            ".tag": "folder",
            "id": folder_id,
            "name": name,
            "path_lower": path.lower(),
            "path_display": path,
            **({"sharing_info": sharing} if sharing else {}),
        }

    def _file(self, parent: str, name: str, text: str, *, size: int | None = None) -> str:
        file_id = f"id:file{len(self.entries)}"
        path = self._path(parent, name)
        self.parents[file_id] = parent
        self.bytes[file_id] = text.encode()
        entry = {
            ".tag": "file",
            "id": file_id,
            "name": name,
            "path_lower": path.lower(),
            "path_display": path,
            "client_modified": iso(self.now),
            "server_modified": iso(self.early()),
            "rev": f"rev{len(self.entries):09d}",
            "size": len(text.encode()) if size is None else size,
            "is_downloadable": True,
            "content_hash": f"hash of {text}",
            "has_explicit_shared_members": False,
        }
        if parent == _SHARED:
            entry["sharing_info"] = {"read_only": False, "parent_shared_folder_id": _SHARE}
        self.entries[file_id] = entry
        if parent != _OTHER and name.endswith(".txt") and size is None:
            readers = self.both if parent == _SHARED else self.only_me
            self.expected[file_id] = Expect(name, readers, content=text.encode())
        return file_id

    def _gone(self, item_id: str) -> None:
        entry = self.entries[item_id]
        kept = {name: entry[name] for name in ("name", "path_lower", "path_display")}
        self.journal.append({".tag": "deleted", **kept})

    def add_item(self, title: str, text: str) -> str:
        file_id = self._file(_DOCS, f"{title}.txt", text)
        self.journal.append(self.entries[file_id])
        return file_id

    def edit(self) -> None:
        text = self.own("28 days from now on").encode()
        self.bytes[self.first] = text
        self.entries[self.first] = {
            **self.entries[self.first],
            "rev": "rev-new",
            "size": len(text),
            "content_hash": "hash-new",
            "server_modified": iso(self.tick()),
        }
        self.journal.append(self.entries[self.first])
        self.expected[self.first] = Expect("Holidays.txt", self.only_me, content=text)

    def _put(self, item_id: str, parent: str, name: str, **changes: Any) -> None:
        """Another place or name: the old path is deleted, the new one appears."""
        self._gone(item_id)
        path = self._path(parent, name)
        entry = {**self.entries[item_id], "name": name, "rev": "rev-moved", **changes}
        self.entries[item_id] = {**entry, "path_lower": path.lower(), "path_display": path}
        self.parents[item_id] = parent
        if parent != _OTHER:
            self.journal.append(self.entries[item_id])

    def rename(self) -> None:
        self._put(self.first, _DOCS, "Vacation.txt")
        content = self.expected[self.first].content
        self.expected[self.first] = Expect("Vacation.txt", self.only_me, content=content)

    def move(self) -> None:
        """One file into the shared folder, one out of the chosen folder."""
        shared = {"read_only": False, "parent_shared_folder_id": _SHARE}
        self._put(self.first, _SHARED, "Holidays.txt", sharing_info=shared)
        content = self.expected[self.first].content
        self.expected[self.first] = Expect("Holidays.txt", self.both, content=content)
        self._put(self.second, _OTHER, "Sick leave.txt", sharing_info=None)
        del self.expected[self.second]

    def delete(self) -> None:
        self._gone(self.second)
        del self.entries[self.second], self.expected[self.second]

    def access_lost(self) -> None:
        self.members[_SHARE] = ["olga"]
        for item_id in (_SHARED, self.second):
            want = self.expected[item_id]
            self.expected[item_id] = Expect(want.title, self.only_me, content=want.content)

    def add_sparse(self) -> None:
        file_id = self._file(_DOCS, "Sparse.txt", "almost nothing known")
        for name in ("content_hash", "has_explicit_shared_members", "is_downloadable"):
            del self.entries[file_id][name]
        del self.entries[file_id]["path_display"], self.entries[file_id]["path_lower"]

    def add_odd(self) -> None:
        self._file(_DOCS, "Huge.txt", "small in truth", size=10**12)
        self._file(_DOCS, "Empty.txt", "", size=0)
        broken = self._file(_DOCS, "Broken.txt", "cannot be downloaded")
        self.broken.add(broken)
        self.expected[broken] = Expect("Broken.txt", self.only_me)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        error = {"reason": {".tag": "too_many_requests"}, "retry_after": seconds}
        body = {"error_summary": "too_many_requests/..", "error": error}
        return Answer(429, headers={"retry-after": str(seconds)}, json=body)

    def unauthorized(self) -> Answer:
        tag = "expired_access_token" if self.auth.access == "expired" else "invalid_access_token"
        return Answer(401, json={"error_summary": f"{tag}/..", "error": {".tag": tag}})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        content = call.path == "/2/files/download"
        host = "content.dropboxapi.com" if content else "api.dropboxapi.com"
        check(call.host == host, "the endpoint is on another host")
        if not content:
            check(call.headers["content-type"] == "application/json", "arguments are JSON")

    @staticmethod
    def _failed(tag: str) -> Answer:
        kind, _, reason = tag.partition("/")
        error = {".tag": kind, kind: {".tag": reason}}
        return Answer(409, json={"error_summary": f"{tag}/..", "error": error})

    @staticmethod
    def _arguments(call: Call, required: set[str], known: set[str] = frozenset()) -> Any:
        given = set(call.json or {})
        check(required <= given <= required | known, f"arguments {sorted(given)}")
        return call.json

    def _listing(self, where: str, rows: list[Any], limit: int, token: str | None) -> Answer:
        shown, following = self.paging.cut(
            where, rows, limit=limit, token=token, main=where == f"tree {_DOCS}"
        )
        cursor = following
        if cursor is None:
            cursor = f"end.{self.name}.{len(self.ends)}"
            self.ends[cursor] = len(self.journal)
        body = {"entries": shown, "cursor": cursor, "has_more": following is not None}
        return Answer(200, json=body)

    def _tree(self, root: str) -> list[dict[str, Any]]:
        """Dropbox lists the folder itself too when it lists everything below it."""

        def inside(item_id: str) -> bool:
            return item_id == root or (item_id != "" and inside(self.parents[item_id]))

        return [entry for item_id, entry in self.entries.items() if inside(item_id)]

    @route("POST", "/2/files/list_folder")
    def _list_folder(self, call: Call) -> Answer:
        ask = self._arguments(call, {"path"}, _LIST_FIELDS)
        limit = ask.get("limit", 500)
        check(1 <= limit <= 2000, "limit is between 1 and 2000")
        root = ask["path"]
        if root == "":
            check(not ask.get("recursive"), "the connector must not read everything")
            top = [entry for item, entry in self.entries.items() if self.parents[item] == ""]
            return self._listing("top", top, limit, None)
        if root not in self.entries:
            return self._failed("path/not_found")
        self.snapshot = (self._tree(root), limit)
        return self._listing(f"tree {root}", self.snapshot[0], limit, None)

    @route("POST", "/2/files/list_folder/continue")
    def _list_more(self, call: Call) -> Answer:
        cursor = self._arguments(call, {"cursor"})["cursor"]
        if cursor in self.ends:
            start = self.ends[cursor]
            news = self.journal[start : start + 2]
            following = f"end.{self.name}.{len(self.ends)}"
            self.ends[following] = start + len(news)
            more = start + len(news) < len(self.journal)
            return Answer(200, json={"entries": news, "cursor": following, "has_more": more})
        where = self.paging.handed.get(cursor, ("nowhere",))[0]
        if where == "top":
            top = [entry for item, entry in self.entries.items() if self.parents[item] == ""]
            return self._listing("top", top, 2, cursor)
        return self._listing(where, self.snapshot[0], self.snapshot[1], cursor)

    @route("POST", "/2/files/download")
    def _download(self, call: Call) -> Answer:
        check(not call.request.content, "the argument belongs in the header")
        ask = json.loads(call.headers["dropbox-api-arg"])
        check(set(ask) == {"path"}, "unknown download arguments")
        file_id = ask["path"]
        if file_id in self.broken:
            return self._failed("path/restricted_content")
        if file_id not in self.entries:
            return self._failed("path/not_found")
        result = json.dumps(self.entries[file_id])
        return Answer(200, content=self.bytes[file_id], headers={"dropbox-api-result": result})

    @route("POST", "/2/users/get_current_account")
    def _me(self, call: Call) -> Answer:
        check(call.request.content == b"null", "an endpoint without arguments takes null")
        root = {".tag": "user", "root_namespace_id": "3235641", "home_namespace_id": "3235641"}
        return Answer(200, json={**self._account("dbid:olga"), "root_info": root})

    def _account(self, account_id: str) -> dict[str, Any]:
        email = self.person(account_id.removeprefix("dbid:"))
        known = {"account_id": account_id, "email": email, "email_verified": True}
        return {**known, "disabled": False}

    @route("POST", "/2/users/get_account_batch")
    def _accounts(self, call: Call) -> Answer:
        ids = self._arguments(call, {"account_ids"})["account_ids"]
        check(ids and len(set(ids)) == len(ids), "account_ids is empty or has duplicates")
        return Answer(200, json=[self._account(account_id) for account_id in ids])

    @route("POST", "/2/sharing/list_folders")
    def _shared_folders(self, call: Call) -> Answer:
        ask = self._arguments(call, set(), {"limit", "actions"})
        check(1 <= ask.get("limit", 1000) <= 1000, "limit is at most 1000")
        return Answer(200, json={"entries": [{"shared_folder_id": _SHARE, "name": "Shared"}]})

    def _member_page(self, listing: str, names: list[str], cursor: str | None) -> Answer:
        rows = [
            {
                "access_type": {".tag": "owner" if name == "olga" else "viewer"},
                "user": {"account_id": f"dbid:{name}", "same_team": False},
            }
            for name in names
        ]
        shown, following = self.paging.cut(listing, rows, limit=1, token=cursor)
        body = {"users": shown, "groups": [], "invitees": []}
        return Answer(200, json={**body, **({"cursor": following} if following else {})})

    @route("POST", "/2/sharing/list_folder_members")
    def _folder_members(self, call: Call) -> Answer:
        ask = self._arguments(call, {"shared_folder_id"}, {"limit", "actions", "path"})
        if ask["shared_folder_id"] not in self.members:
            return self._failed("access_error/invalid_id")
        return self._member_page("folder members", self.members[_SHARE], None)

    @route("POST", "/2/sharing/list_folder_members/continue")
    def _more_folder_members(self, call: Call) -> Answer:
        cursor = self._arguments(call, {"cursor"})["cursor"]
        return self._member_page("folder members", self.members[_SHARE], cursor)

    @route("POST", "/2/sharing/list_file_members")
    def _file_members(self, call: Call) -> Answer:
        ask = self._arguments(call, {"file"}, {"limit", "actions", "include_inherited"})
        check(1 <= ask.get("limit", 100) <= 300, "limit is at most 300")
        names = self.own_members.get(ask["file"], [])
        return self._member_page(f"members {ask['file']}", names, None)


SIMULATION = Dropbox
