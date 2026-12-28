"""An Egnyte domain."""
# ruff: noqa: RUF012

from __future__ import annotations

import hashlib
from datetime import datetime
from email.utils import format_datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://developers.egnyte.com/integration/cfs/api-docs"
_FIRST_EVENT = 16_321
_LISTING = ("list_content", "count", "offset", "sort_by", "sort_direction", "perms")


def _id(*parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, "/".join(parts)))


class Egnyte(Service):
    key = "egnyte"
    docs = (
        f"{_API}/file-system-management",
        f"{_API}/events-api",
        f"{_API}/permissions-api",
        f"{_API}/user-management-api",
        f"{_API}/group-management",
        f"{_API}/best-practices",
        "https://egnyte.github.io/integrations-cookbook/throttling.html",
    )
    pages = 4
    main_route = "folder_by_id"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    narrows = True

    def __init__(self, name: str) -> None:
        # Every customer has a host of its own.
        host = f"https://{name}.egnyte.com"
        self.api_hosts = frozenset({f"{name}.egnyte.com"})
        self.connect = {"domain": name}
        self.sign_in = SignIn(
            docs=(f"{_API}/authentication",),
            authorize_url=f"{host}/puboauth/token",
            token_url=f"{host}/puboauth/token",
            scopes=("Egnyte.filesystem", "Egnyte.permission", "Egnyte.user", "Egnyte.group"),
            exchange_extra=("scope",),
            rotates=True,
            expires_in=2_592_000,
            revoke=Revoke("POST", f"{host}/pubapi/v1/tokens/revoke", "form"),
        )
        super().__init__(name)

    def seed(self) -> None:
        self.chosen, self.inner = _id(self.name, "handbook"), _id(self.name, "travel")
        self.other = _id(self.name, "other")
        self.settings = {"folders": [self.chosen]}
        self.folders: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        self.events: list[dict[str, Any]] = []
        self.broken: set[str] = set()
        self.team = _id(self.name, "team")
        self.numbers = {"olga": 101, "vera": 102, "gino": 103, "stan": 104}
        # Folder -> what is set on it; folders below inherit it.
        self.perms: dict[str, dict[str, dict[str, str]]] = {
            "shared": {"groups": {"All Administrators": "Owner"}},
            self.chosen: {"users": {"vera": "Viewer"}},
            self.inner: {"groups": {"Travel team": "Editor"}},
        }
        self._folder("shared", "", "Shared")
        self._folder(self.chosen, "shared", self.own("Handbook"))
        self._folder(self.inner, self.chosen, self.own("Travel & more"))
        self._folder(self.other, "shared", "Not chosen")
        for folder in (self.chosen, self.inner):
            title = self.folders[folder]["name"]
            self.expected[f"folder:{folder}"] = Expect(title, self._people(folder))
        self.first = self._file(self.chosen, "Holidays.txt", self.own("30 days"))
        self.second = self._file(self.chosen, "Sick leave.txt", self.own("Call before nine"))
        self._file(self.inner, "Hotels.txt", self.own("Up to 150"))
        self._file(self.other, "Secret.txt", "not chosen")
        self._file(self.chosen, "Photo.png", "an image")

    # -- data ------------------------------------------------------------------------

    def _chain(self, folder: str) -> list[str]:
        chain = [folder]
        while self.folders[chain[-1]]["parent"]:
            chain.append(self.folders[chain[-1]]["parent"])
        return chain

    def _effective(self, folder: str) -> dict[str, dict[str, str]]:
        found: dict[str, dict[str, str]] = {"users": {}, "groups": {}}
        for level in reversed(self._chain(folder)):
            for kind, entries in self.perms.get(level, {}).items():
                found[kind].update(entries)
        return found

    def _people(self, folder: str) -> frozenset[str]:
        effective = self._effective(folder)
        names = {name for name, level in effective["users"].items() if level != "None"}
        names |= {"olga"} if "All Administrators" in effective["groups"] else set()
        names |= {"gino"} if "Travel team" in effective["groups"] else set()
        return frozenset(self.person(name) for name in names)

    def _path(self, folder: str, name: str = "") -> str:
        names = [self.folders[level]["name"] for level in reversed(self._chain(folder))]
        return "/" + "/".join([*names, *([name] if name else [])])

    def _folder(self, folder_id: str, parent: str, name: str) -> None:
        self.folders[folder_id] = {"name": name, "parent": parent, "at": self.early()}

    def _file(self, parent: str, name: str, text: str, *, size: int | None = None) -> str:
        file_id = _id(self.name, "file", str(len(self.files)))
        self.files[file_id] = {"name": name, "parent": parent, "gone": False}
        self._write(file_id, text, self.tick() if self.events else self.early(), size)
        if parent in (self.chosen, self.inner) and name.endswith(".txt") and size is None:
            self.expected[f"file:{file_id}"] = Expect(
                name, self._people(parent), content=text.encode()
            )
        return file_id

    def _write(self, file_id: str, text: str, at: datetime, size: int | None = None) -> None:
        self.bytes[file_id] = text.encode()
        entry = self.files[file_id]
        entry["num_versions"] = entry.get("num_versions", 0) + 1
        entry.update(
            checksum=hashlib.sha512(text.encode()).hexdigest(),
            entry_id=_id(file_id, str(entry["num_versions"])),
            size=len(text.encode()) if size is None else size,
            last_modified=format_datetime(at, usegmt=True),
            uploaded_by="olga",
        )

    def _event(self, kind: str, data: dict[str, Any], action: str = "") -> None:
        number = _FIRST_EVENT + len(self.events) + 1
        self.events.append(
            {
                "id": number,
                "timestamp": millis(self.tick()),
                "action_source": "WebUI",
                "actor": 101,
                "type": kind,
                "action": action,
                "data": data,
            }
        )

    def _file_event(self, action: str, file_id: str, source: str = "") -> None:
        entry = self.files[file_id]
        data = {
            "target_path": self._path(entry["parent"], entry["name"]),
            "target_id": entry["entry_id"],
            "target_group_id": file_id,
            "is_folder": False,
        }
        if source:
            data |= {"source_path": source, "source_group_id": file_id}
        self._event("file_system", data, action)

    def _permission_event(self, folder: str) -> None:
        change = {"action": "ADD", "entry": {"subject": "/user/102", "priv": "NONE"}}
        details = {
            "changeGroupEvents": [],
            "changePermissionEvent": {"changedPermissions": [change]},
            "changeContext": None,
            "targetFolderId": folder,
            "groupChange": False,
        }
        self._event(
            "permission_change",
            {
                "target_path": self._path(folder),
                "is_folder": False,
                "eventTypeSpecificAttributes": details,
            },
        )

    def _expect(self, file_id: str) -> None:
        entry = self.files[file_id]
        self.expected[f"file:{file_id}"] = Expect(
            entry["name"], self._people(entry["parent"]), content=self.bytes[file_id]
        )

    def add_item(self, title: str, text: str) -> str:
        file_id = self._file(self.chosen, f"{title}.txt", text)
        self._file_event("create", file_id)
        return f"file:{file_id}"

    def edit(self) -> None:
        self._write(self.first, self.own("28 days from now on"), self.tick())
        self._expect(self.first)
        self._file_event("create", self.first)

    def rename(self) -> None:
        before = self._path(self.chosen, self.files[self.first]["name"])
        self.files[self.first]["name"] = "Vacation.txt"
        self._expect(self.first)
        self._file_event("move", self.first, before)

    def move(self) -> None:
        """One file into a folder more people read, one out of the chosen folder, and the
        folder itself to another name: everything below it follows."""
        for file_id, folder in ((self.first, self.inner), (self.second, self.other)):
            before = self._path(self.chosen, self.files[file_id]["name"])
            self.files[file_id]["parent"] = folder
            self._file_event("move", file_id, before)
        self._expect(self.first)
        del self.expected[f"file:{self.second}"]
        before = self._path(self.chosen)
        self.folders[self.chosen]["name"] = self.own("Manual")
        self.expected[f"folder:{self.chosen}"] = Expect(
            self.own("Manual"), self._people(self.chosen)
        )
        data = {"target_path": self._path(self.chosen), "source_path": before, "is_folder": True}
        self._event("file_system", data, "move")

    def delete(self) -> None:
        self.files[self.second]["gone"] = True
        del self.expected[f"file:{self.second}"]
        self._file_event("delete", self.second)

    def _refresh_readers(self) -> None:
        for item_id, want in list(self.expected.items()):
            kind, _, number = item_id.partition(":")
            folder = number if kind == "folder" else self.files[number]["parent"]
            self.expected[item_id] = Expect(
                want.title, self._people(folder), want.text, want.content
            )

    def access_lost(self) -> None:
        """On the chosen folder; the folder below inherits it."""
        self.perms[self.chosen] = {}
        self._permission_event(self.chosen)
        self._refresh_readers()

    def restricts(self) -> str:
        return f"file:{self.first}"

    def restrict(self) -> str:
        secret = self.own("secret from now on")
        self._write(self.first, secret, self.tick())
        self._file_event("create", self.first)
        self.access_lost()
        self._expect(self.first)
        return secret

    def add_sparse(self) -> None:
        file_id = self._file(self.chosen, "Sparse.txt", "almost nothing known")
        for name in ("checksum", "last_modified", "entry_id", "size", "uploaded_by"):
            self.files[file_id][name] = None

    def add_odd(self) -> None:
        self._file(self.chosen, "Huge.txt", "small in truth", size=10**12)
        self._file(self.chosen, "Empty.txt", "", size=0)
        broken = self._file(self.chosen, "Broken.txt", "cannot be downloaded")
        self.broken.add(broken)
        self.expected[f"file:{broken}"] = Expect("Broken.txt", self._people(self.chosen))

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        headers = {"X-Mashery-Error-Code": "ERR_403_DEVELOPER_OVER_QPS"}
        return Answer(403, headers={**headers, "Retry-After": str(seconds)})

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"Errors": [{"description": "Not found", "code": "404"}]})

    def _shown_file(self, file_id: str) -> dict[str, Any]:
        entry = self.files[file_id]
        kept = {name: value for name, value in entry.items() if name not in ("parent", "gone")}
        return {
            **{name: value for name, value in kept.items() if value is not None},
            "group_id": file_id,
            "parent_id": entry["parent"],
            "path": self._path(entry["parent"], entry["name"]),
            "is_folder": False,
            "locked": False,
        }

    def _shown_folder(self, folder: str) -> dict[str, Any]:
        entry = self.folders[folder]
        at = int(entry["at"].timestamp() * 1000)
        return {
            "name": entry["name"],
            "path": self._path(folder),
            "folder_id": folder,
            "parent_id": entry["parent"] or "root",
            "lastModified": at,
            "uploaded": at,
            "is_folder": True,
        }

    def _listing(self, call: Call, folder: str) -> Answer:
        for name in ("list_content", "perms"):
            check(call.query.get(name, "true") in ("true", "false"), f"{name} is a boolean")
        check(call.query.get("sort_by", "name") == "name", "an unknown order")
        check(call.query.get("sort_direction", "ascending") == "ascending", "an unknown order")
        body = self._shown_folder(folder)
        if call.query.get("perms") == "true":
            body["permissions"] = {
                kind: [{"subject": s, "permission": p} for s, p in entries.items()]
                for kind, entries in self._effective(folder).items()
            }
        if call.query.get("list_content") != "true":
            return Answer(200, json=body)
        rows = [
            *(self._shown_folder(f) for f, e in self.folders.items() if e["parent"] == folder),
            *(
                self._shown_file(f)
                for f, e in self.files.items()
                if e["parent"] == folder and not e["gone"]
            ),
        ]
        start = int(call.query.get("offset", "0"))
        shown, total = self._window(rows, start, int(call.query["count"]), folder == self.chosen)
        return Answer(
            200,
            json={
                **body,
                "count": len(shown),
                "offset": start,
                "total_count": total,
                "folders": [row for row in shown if row["is_folder"]],
                "files": [row for row in shown if not row["is_folder"]],
            },
        )

    def _window(
        self, rows: list[dict[str, Any]], start: int, count: int, main: bool
    ) -> tuple[list[dict[str, Any]], int]:
        check(0 < count <= 1000 and start >= 0, "a window that cannot be")
        # Smaller pages than asked for, so that a folder has several.
        size = min(count, 3)
        quirk = self.paging.quirk if main and not self.paging.quirk_used else ""
        if main and self.paging.quirk == "endless":
            self.paging.quirk_used = True
            return rows[-size:], start + 10 * size
        if quirk == "empty_page":
            self.paging.quirk_used = True
            return [], len(rows)
        if quirk == "repeated_item" and start > 0:
            self.paging.quirk_used = True
            start -= 1
        return rows[start : start + size], len(rows)

    @route("GET", "/pubapi/v1/fs/ids/folder/{folder}", optional=_LISTING)
    def _folder_by_id(self, call: Call, folder: str) -> Answer:
        return self._listing(call, folder) if folder in self.folders else self._missing()

    @route("GET", "/pubapi/v1/fs/ids/file/{file}")
    def _file_by_id(self, call: Call, file: str) -> Answer:
        if file not in self.files or self.files[file]["gone"]:
            return self._missing()
        return Answer(200, json=self._shown_file(file))

    @route("GET", "/pubapi/v1/fs/{path:path}", optional=_LISTING)
    def _folder_by_path(self, call: Call, path: str) -> Answer:
        found = [f for f in self.folders if self._path(f).casefold() == f"/{path}".casefold()]
        return self._listing(call, found[0]) if found else self._missing()

    @route("GET", "/pubapi/v1/fs-content/ids/file/{file}", optional=("entry_id",))
    def _content(self, call: Call, file: str) -> Answer:
        if file in self.broken:
            return Answer(403, json={"Errors": [{"description": "Forbidden", "code": "403"}]})
        if file not in self.files or self.files[file]["gone"]:
            return self._missing()
        return Answer(200, content=self.bytes[file])

    @route("GET", "/pubapi/v1/events/cursor")
    def _event_cursor(self, call: Call) -> Answer:
        body = {"latest_event_id": _FIRST_EVENT + len(self.events), "oldest_event_id": 16_000}
        return Answer(200, json={**body, "timestamp": millis(self.now)})

    @route(
        "GET", "/pubapi/v2/events", query=("id",), optional=("folder", "suppress", "type", "count")
    )
    def _event_list(self, call: Call) -> Answer:
        check(1 <= int(call.query.get("count", "50")) <= 100, "count is 1 to 100")
        kinds = call.query.get("type", "file_system|note|permission_change").split("|")
        check(set(kinds) <= {"file_system", "note", "permission_change"}, "an unknown type")
        start = int(call.query["id"]) - _FIRST_EVENT
        if not 0 <= start <= len(self.events):
            return self._missing()
        # Smaller pages than asked for.
        shown = self.events[start : start + 2]
        if not shown:
            return Answer(204)
        return Answer(
            200,
            json={
                "latest_id": shown[-1]["id"],
                "oldest_id": shown[0]["id"],
                "count": len(shown),
                "events": [event for event in shown if event["type"] in kinds],
            },
        )

    def _scim(self, call: Call, rows: list[dict[str, Any]]) -> Answer:
        start = int(call.query.get("startIndex", "1"))
        count = int(call.query.get("count", "100"))
        check(start >= 1 and 1 <= count <= 100, "startIndex from 1, count up to 100")
        shown = rows[start - 1 : start - 1 + min(count, 2)]
        body = {"totalResults": len(rows), "itemsPerPage": len(shown), "startIndex": start}
        return Answer(200, json={**body, "resources": shown})

    @route("GET", "/pubapi/v2/users", optional=("startIndex", "count", "filter"))
    def _users(self, call: Call) -> Answer:
        rows = [
            {
                "id": number,
                "userName": name,
                "email": self.person(name),
                "emailChangePending": False,
                "active": True,
                "locked": False,
                "userType": "admin" if name == "olga" else "power",
                "isServiceAccount": False,
            }
            for name, number in self.numbers.items()
        ]
        return self._scim(call, rows)

    @route("GET", "/pubapi/v2/groups", optional=("startIndex", "count", "filter"))
    def _groups(self, call: Call) -> Answer:
        return self._scim(call, [{"id": self.team, "displayName": "Travel team"}])

    @route("GET", "/pubapi/v2/groups/{group}")
    def _group(self, call: Call, group: str) -> Answer:
        if group != self.team:
            return self._missing()
        members = [{"username": "gino", "value": self.numbers["gino"], "display": "Gino"}]
        return Answer(200, json={"id": group, "displayName": "Travel team", "members": members})


SIMULATION = Egnyte
