"""A Google Drive account with a chosen folder and a shared drive."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import NOT_REPORTED, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developers.google.com/workspace/drive/api"
_READ = "https://www.googleapis.com/auth/drive.readonly"
_GOOGLE = "application/vnd.google-apps"
_FOLDER, _DOC, _SHEET = f"{_GOOGLE}.folder", f"{_GOOGLE}.document", f"{_GOOGLE}.spreadsheet"
_PDF, _TEXT = "application/pdf", "text/plain"
# What ``ref-export-formats`` lists for the kinds used here.
_EXPORTS = {
    _DOC: {"text/plain", "text/markdown", "text/html", _PDF},
    _SHEET: {"text/csv", _PDF},
    f"{_GOOGLE}.script": {f"{_GOOGLE}.script+json"},
}
_FILE_FIELDS = {
    "id",
    "name",
    "mimeType",
    "parents",
    "modifiedTime",
    "createdTime",
    "webViewLink",
    "owners",
    "permissions",
    "size",
    "md5Checksum",
    "trashed",
    "driveId",
}
_CHANGE_FIELDS = {"changeType", "removed", "fileId", "driveId", "file", "time"}
_BELOW = re.compile(r"'([\w-]+)' in parents and trashed = false")


def _fields(mask: str) -> set[str]:
    return set(re.findall(r"\w+", mask))


def _error(status: int, reason: str, message: str = "simulated", **headers: str) -> Answer:
    error = {"domain": "global", "reason": reason, "message": message}
    body = {"error": {"errors": [error], "code": status, "message": message}}
    return Answer(status, json=body, headers=headers)


class GoogleDrive(Service):
    key = "google_drive"
    docs = (
        "https://www.googleapis.com/discovery/v1/apis/drive/v3/rest",
        f"{_DOCS}/guides/manage-changes",
        f"{_DOCS}/guides/ref-export-formats",
        f"{_DOCS}/guides/handle-errors",
    )
    sign_in = SignIn(
        docs=(
            "https://developers.google.com/identity/protocols/oauth2/web-server",
            "https://accounts.google.com/.well-known/openid-configuration",
        ),
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scopes=(_READ,),
        authorize_extra={"access_type": "offline", "prompt": "consent"},
        refresh_extra=("scope",),
        rotates=False,
        omits_refresh=True,
        revoke=Revoke("POST", "https://oauth2.googleapis.com/revoke", "form"),
        answer=lambda: {"scope": _READ},
    )
    api_hosts = frozenset({"www.googleapis.com"})
    pages = 6
    main_route = "files"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
    }
    unsupported = {"access_lost": "the connector does not report who may open a file"}

    def seed(self) -> None:
        self.files: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        self.log: list[dict[str, Any]] = []
        self.seeded = False
        self.root = self._add("My Drive", _FOLDER, None)
        self.chosen = self._add("Company", _FOLDER, self.root)
        self.outside = self._add("Private", _FOLDER, self.root)
        self.settings = {"folder_ids": [self.chosen]}
        self.first = self._file("Handbook", "How we work", _DOC)
        self.second = self._file("Prices.pdf", "Ten chairs", _PDF)
        self.inner = self._add("Contracts", _FOLDER, self.chosen, wanted=True)
        self._file("Numbers", "a,b\n1,2", _SHEET)
        self._file("Film.mp4", "moving pictures", "video/mp4")
        self._file("Rent.txt", "Every month", _TEXT, self.inner)
        self.deep = self._add("Old", _FOLDER, self.inner, wanted=True)
        self._file("Lease.txt", "From last year", _TEXT, self.deep)
        self._file("Diary.txt", "not chosen", _TEXT, self.outside, wanted=False)
        self.seeded = True

    # -- data ------------------------------------------------------------------------

    def _add(
        self,
        name: str,
        kind: str,
        parent: str | None,
        *,
        wanted: bool = False,
        **more: Any,
    ) -> str:
        file_id = f"1{self.name}-{len(self.files) + 1:03d}"
        moment = millis(self.tick() if self.seeded else self.early())
        person = {"displayName": "Olga", "emailAddress": self.person("olga")}
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "mimeType": kind,
            "parents": [parent] if parent else [],
            "createdTime": moment,
            "modifiedTime": moment,
            "webViewLink": f"https://drive.google.com/file/d/{file_id}/view",
            "owners": [person],
            "permissions": [{"id": "1", "type": "user", "role": "owner", **person}],
            "trashed": False,
            **more,
        }
        self._changed(file_id)
        if wanted:
            self.expected[file_id] = Expect(name, NOT_REPORTED)
        return file_id

    def _file(
        self,
        name: str,
        text: str,
        kind: str,
        folder: str | None = None,
        *,
        wanted: bool = True,
        mark: bool = True,
    ) -> str:
        content = (self.own(text) if mark else text).encode()
        content = b"%PDF-1.7 " + content if kind == _PDF else content
        native = kind.startswith(_GOOGLE)
        more = {} if native else {"size": str(len(content)), "md5Checksum": "0" * 32}
        file_id = self._add(name, kind, folder or self.chosen, **more)
        self.bytes[file_id] = content
        if wanted:
            self._expect(file_id)
        return file_id

    def _expect(self, file_id: str) -> None:
        file = self.files[file_id]
        content = None if file["mimeType"] == "video/mp4" else self.bytes[file_id]
        self.expected[file_id] = Expect(file["name"], NOT_REPORTED, content=content)

    def _changed(self, file_id: str) -> None:
        self.log.append({"changeType": "file", "fileId": file_id, "removed": False})

    def _change(self, file_id: str, **values: Any) -> None:
        self.files[file_id].update(values, modifiedTime=millis(self.tick()))
        self._changed(file_id)

    def add_item(self, title: str, text: str) -> str:
        return self._file(title, text, _TEXT, mark=False)

    def new(self) -> None:
        super().new()
        folder = self._add("Newer", _FOLDER, self.inner, wanted=True)
        self._file("Deep.txt", "in a new folder", _TEXT, folder)
        self._file("Secret.txt", "not chosen either", _TEXT, self.outside, wanted=False)

    def edit(self) -> None:
        for file_id, text in ((self.first, "How we work now"), (self.second, "Twelve chairs")):
            content = self.own(text).encode()
            self.bytes[file_id] = b"%PDF-1.7 " + content if file_id == self.second else content
            self._change(file_id)
            self._expect(file_id)

    def rename(self) -> None:
        self._change(self.first, name=self.own("Guide"))
        self._expect(self.first)

    def move(self) -> None:
        """One file leaves the chosen folder, and a folder with a file comes into it.

        Only the folder itself is in the change log then, without a new time of change.
        """
        self.files[self.second]["parents"] = [self.outside]
        self._changed(self.second)
        del self.expected[self.second]
        self.files[self.outside]["parents"] = [self.inner]
        self._changed(self.outside)
        self.expected[self.outside] = Expect("Private", NOT_REPORTED)
        for file_id, file in self.files.items():
            if file["parents"] == [self.outside]:
                self._expect(file_id)

    def delete(self) -> None:
        self._change(self.first, trashed=True)
        del self.files[self.second]
        self.log.append({"changeType": "file", "fileId": self.second, "removed": True})
        for file_id in (self.first, self.second):
            del self.expected[file_id]

    def add_sparse(self) -> None:
        file_id = self._file("Bare.txt", "nothing else known", _TEXT)
        for name in ("webViewLink", "owners", "permissions", "size", "md5Checksum", "createdTime"):
            del self.files[file_id][name]

    def add_odd(self) -> None:
        for kind in ("form", "shortcut", "map"):
            file_id = self._add(kind, f"{_GOOGLE}.{kind}", self.chosen, wanted=True)
            self.bytes[file_id] = b""
        closed = self._file("Closed", "export is switched off", _DOC)
        del self.bytes[closed]
        self.expected[closed] = Expect("Closed", NOT_REPORTED)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return _error(403, "userRateLimitExceeded", **{"Retry-After": str(seconds)})

    def unauthorized(self) -> Answer:
        return _error(401, "authError", "Invalid Credentials")

    def _shown(self, file: dict[str, Any], fields: set[str]) -> dict[str, Any]:
        return {name: value for name, value in file.items() if name in fields}

    @route(
        "GET",
        "/drive/v3/files",
        optional=(
            "q",
            "fields",
            "pageSize",
            "orderBy",
            "pageToken",
            "corpora",
            "supportsAllDrives",
            "includeItemsFromAllDrives",
        ),
    )
    def _files(self, call: Call) -> Answer:
        query, size = call.query.get("q", ""), int(call.query.get("pageSize", "100"))
        check(1 <= size <= 1000, "pageSize is between 1 and 1000")
        check(call.query.get("orderBy") in (None, "modifiedTime"), "an unknown order")
        if call.query.get("includeItemsFromAllDrives") == "true":
            check(call.query.get("supportsAllDrives") == "true", "supportsAllDrives is needed")
        fields = _fields(call.query.get("fields", ""))
        check(
            fields <= _FILE_FIELDS | {"files", "nextPageToken", "incompleteSearch"},
            "an unknown field",
        )
        below = _BELOW.fullmatch(query)
        check(below is not None or query == "trashed = false", f"an unknown query: {query}")
        rows = [
            file
            for file in self.files.values()
            if not file["trashed"] and (below is None or below[1] in file["parents"])
        ]
        rows.sort(key=lambda file: str(file["modifiedTime"]))
        page, following = self.paging.cut(
            query, rows, limit=size, token=call.query.get("pageToken"), main=True
        )
        body: dict[str, Any] = {"files": [self._shown(file, fields) for file in page]}
        body |= {"incompleteSearch": False}
        body |= {"nextPageToken": following} if following else {}
        return Answer(200, json=body)

    @route("GET", "/drive/v3/changes/startPageToken", optional=("supportsAllDrives", "driveId"))
    def _start(self, call: Call) -> Answer:
        return Answer(200, json={"startPageToken": self._position(len(self.log))})

    def _position(self, place: int) -> str:
        return f"{self.name}{place}"

    @route(
        "GET",
        "/drive/v3/changes",
        query=("pageToken",),
        optional=(
            "fields",
            "pageSize",
            "includeRemoved",
            "supportsAllDrives",
            "includeItemsFromAllDrives",
        ),
    )
    def _changes(self, call: Call) -> Answer:
        token, size = call.query["pageToken"], int(call.query.get("pageSize", "100"))
        check(token.startswith(self.name), "a position of somebody else")
        start = int(token.removeprefix(self.name))
        check(start <= len(self.log) and 1 <= size <= 1000, "an unknown position or page size")
        fields = _fields(call.query.get("fields", ""))
        known = _FILE_FIELDS | _CHANGE_FIELDS | {"changes", "nextPageToken", "newStartPageToken"}
        check(fields <= known, "an unknown field")
        end = min(start + size, len(self.log))
        rows = []
        for change in self.log[start:end]:
            file = self.files.get(change["fileId"])
            # A change shows the file as it is now; a deleted one is not there any more.
            shown = {"file": self._shown(file, fields)} if file else {"removed": True}
            rows.append({**change, **shown})
        name = "nextPageToken" if end < len(self.log) else "newStartPageToken"
        return Answer(200, json={"changes": rows, name: self._position(end)})

    @route("GET", "/drive/v3/files/{file}", optional=("fields", "alt", "supportsAllDrives"))
    def _get(self, call: Call, file: str) -> Answer:
        found = self.files.get(file)
        if found is None:
            return _error(404, "notFound")
        if "alt" not in call.query:
            return Answer(200, json=self._shown(found, _fields(call.query.get("fields", ""))))
        check(call.query["alt"] == "media", "an unknown form")
        if found["mimeType"].startswith(_GOOGLE):
            return _error(403, "fileNotDownloadable")
        return Answer(200, content=self.bytes[file])

    @route("GET", "/drive/v3/files/{file}/export", query=("mimeType",))
    def _export(self, call: Call, file: str) -> Answer:
        kind = self.files[file]["mimeType"]
        check(call.query["mimeType"] in _EXPORTS.get(kind, ()), f"{kind} has no such export")
        if file not in self.bytes:
            return _error(403, "cannotDownloadFile")
        return Answer(200, content=self.bytes[file])


SIMULATION = GoogleDrive
