"""A Google Drive account with a chosen folder and a chosen shared drive.

Permissions are kept where they were given and worked out for every file as Google documents it:
folders hand them down, a folder with limited access keeps only those given to it directly.
"""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Readers, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developers.google.com/workspace/drive/api"
_AUTH = "https://www.googleapis.com/auth"
_READ = f"{_AUTH}/drive.readonly"
GROUPS = f"{_AUTH}/admin.directory.group.member.readonly"
USERS = f"{_AUTH}/admin.directory.user.readonly"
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
    "hasAugmentedPermissions",
}
_PERMISSION_FIELDS = {
    "id",
    "type",
    "role",
    "emailAddress",
    "displayName",
    "domain",
    "allowFileDiscovery",
    "view",
    "deleted",
    "expirationTime",
    "inheritedPermissionsDisabled",
    "permissionDetails",
}
_DRIVE_FIELDS = {"id", "name", "restrictions"}
_CHANGE_FIELDS = {"changeType", "removed", "fileId", "driveId", "file", "time", "drive"}
_FIND = re.compile(
    r"(?:'root' in parents|name contains '((?:[^'\\\\]|\\\\.)*)')"
    r" and mimeType = 'application/vnd\.google-apps\.folder' and trashed = false"
)
_DIRECTORY = "admin.googleapis.com"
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
        f"{_DOCS}/guides/about-changes",
        f"{_DOCS}/guides/shared-drives-diffs",
        f"{_DOCS}/guides/limited-expansive-access",
        f"{_DOCS}/guides/manage-sharing",
        "https://developers.google.com/workspace/admin/directory/reference/rest/v1/members/list",
        "https://developers.google.com/workspace/admin/directory/reference/rest/v1/users/list",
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
    api_hosts = frozenset({"www.googleapis.com", _DIRECTORY})
    pages = 7
    main_route = "files"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    narrows = True

    def seed(self) -> None:
        self.files: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        # The log of the account under "", and one for every shared drive.
        self.logs: dict[str, list[dict[str, Any]]] = {"": []}
        self.drives: dict[str, dict[str, Any]] = {}
        # Direct permissions by file, folder, or shared drive.
        self.shares: dict[str, list[dict[str, Any]]] = {}
        self.limited: set[str] = set()
        self.not_shown: set[str] = set()
        self.groups = {f"team@{self.name}.example.test": [self._member("gino")]}
        self.users: dict[str, list[dict[str, Any]]] = {}
        # Whether an administrator allowed the Directory API.
        self.directory = False
        self.seeded = False
        # Who signed in.
        self.account = "olga"
        self.root = self._add("My Drive", _FOLDER, None)
        self.chosen = self._add("Company", _FOLDER, self.root)
        self.outside = self._add("Private", _FOLDER, self.root)
        self.sales = self._drive(
            "sales", self._share("olga", "organizer"), self._share("dan"), self._team()
        )
        self.settings = {"folder_ids": [self.chosen, self.sales]}
        self.share(self.chosen, self._share("vera"))
        self.first = self._file("Handbook", "How we work", _DOC)
        self.second = self._file("Prices.pdf", "Ten chairs", _PDF)
        self.inner = self._add("Contracts", _FOLDER, self.chosen, wanted=True)
        self._file("Numbers", "a,b\n1,2", _SHEET)
        self._file("Film.mp4", "moving pictures", "video/mp4")
        self._file("Rent.txt", "Every month", _TEXT, self.inner)
        self.deep = self._add("Old", _FOLDER, self.inner, wanted=True)
        self._file("Lease.txt", "From last year", _TEXT, self.deep)
        self._file("Diary.txt", "not chosen", _TEXT, self.outside, wanted=False)
        self.offer = self._file("Offer.txt", "Two hundred", _TEXT, self.sales)
        self.plan = self._file("Plan.txt", "Grow", _TEXT, self.sales)
        self.share(self.plan, self._share("paul"))
        # Links name nobody.
        self.share(self.second, {"id": "anyoneWithLink", "type": "anyone", "role": "reader"})
        domain = {"type": "domain", "domain": f"{self.name}.example.test", "role": "reader"}
        self.share(self.second, {"id": "d1", "allowFileDiscovery": False, **domain})
        self.update_readers()
        self.seeded = True

    # -- sharing ---------------------------------------------------------------------

    def _member(self, name: str, **more: Any) -> dict[str, Any]:
        entry = {"id": f"9{sum(name.encode())}", "email": self.person(name), "type": "USER"}
        return {**entry, "status": "ACTIVE", **more}

    def _share(self, name: str, role: str = "reader") -> dict[str, Any]:
        number = str(1000 + sum(name.encode()))
        return {"id": number, "type": "user", "role": role, "emailAddress": self.person(name)}

    def _team(self) -> dict[str, Any]:
        email = f"team@{self.name}.example.test"
        return {"id": "77", "type": "group", "role": "reader", "emailAddress": email}

    def _drive(self, name: str, *members: dict[str, Any]) -> str:
        drive_id = f"0A{self.name}-{name}"
        limits = {"driveMembersOnly": False, "domainUsersOnly": False}
        self.drives[drive_id] = {"id": drive_id, "name": self.own(name), "restrictions": limits}
        self.logs[drive_id] = []
        self.shares[drive_id] = list(members)
        return drive_id

    def share(self, file_id: str, row: dict[str, Any]) -> None:
        self.shares.setdefault(file_id, []).append(row)

    def drive_of(self, file_id: str) -> str:
        while self.files.get(file_id, {}).get("parents"):
            file_id = self.files[file_id]["parents"][0]
        return file_id if file_id in self.drives else ""

    def permissions(self, file_id: str) -> list[dict[str, Any]]:
        """Every permission that Google lists for a file, folder, or shared drive."""
        kind = "member" if file_id in self.drives else "file"
        given = {}
        for row in self.shares.get(file_id, []):
            detail = {"permissionType": kind, "role": row["role"], "inherited": False}
            given[row["id"]] = {**row, "permissionDetails": [detail]}
        for parent in self.files.get(file_id, {}).get("parents", []):
            for row in self.permissions(parent):
                if row.get("view"):
                    continue
                details = [{**entry, "inherited": True} for entry in row["permissionDetails"]]
                row = {**row, "permissionDetails": details}
                if file_id in self.limited and row["role"] not in ("owner", "organizer"):
                    row |= {"view": "metadata", "role": "reader"}
                    row["inheritedPermissionsDisabled"] = True
                given.setdefault(row["id"], row)
        return list(given.values())

    def readers(self, file_id: str) -> Readers:
        """The people who can open the content, as far as the connector may know them."""
        if file_id in self.not_shown:
            return UNKNOWN
        found: set[str] = set()
        drive = self.drives.get(self.drive_of(file_id), {"restrictions": {}})
        members_only = drive["restrictions"].get("driveMembersOnly")
        for row in self.permissions(file_id):
            kinds = {entry["permissionType"] for entry in row["permissionDetails"]}
            if row.get("view") or (members_only and "member" not in kinds):
                continue
            if row["type"] == "user":
                found.add(row["emailAddress"])
            elif row["type"] == "group" and self.directory:
                found |= {
                    entry["email"]
                    for entry in self.groups[row["emailAddress"]]
                    if (entry["type"], entry["status"]) == ("USER", "ACTIVE")
                }
            elif row.get("allowFileDiscovery") and self.directory:
                found |= {entry["primaryEmail"] for entry in self.users[row["domain"]]}
        return frozenset(found)

    def update_readers(self) -> None:
        for file_id, want in self.expected.items():
            readers = self.readers(file_id)
            self.expected[file_id] = Expect(want.title, readers, want.text, want.content)

    def sharing_changed(self, file_id: str) -> None:
        """In a shared drive every file below gets an entry; elsewhere this is not promised."""
        self._changed(file_id)
        if drive := self.drive_of(file_id):
            below = [key for key in self.files if file_id in self._above(key)]
            for key in below:
                self._changed(key)
            if file_id == drive:
                self.logs[drive].append({"changeType": "drive", "driveId": drive})
        self.update_readers()

    def _above(self, file_id: str) -> list[str]:
        found: list[str] = []
        while self.files.get(file_id, {}).get("parents"):
            file_id = self.files[file_id]["parents"][0]
            found.append(file_id)
        return found

    def access_lost(self) -> None:
        for place in (self.chosen, self.sales):
            self.shares[place] = [
                row for row in self.shares[place] if row["role"] in ("owner", "organizer")
            ]
            self.sharing_changed(place)

    def open_up(self) -> None:
        self.share(self.first, self._share("paul"))
        self.update_readers()

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("Only for the owner")
        self.shares[self.first] = [r for r in self.shares[self.first] if r["role"] == "owner"]
        self.bytes[self.first] = secret.encode()
        self._change(self.first)
        self._expect(self.first)
        return secret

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
        owner = {"displayName": "Olga", "emailAddress": self.person("olga")}
        self.files[file_id] = {
            "id": file_id,
            "name": name,
            "mimeType": kind,
            "parents": [parent] if parent else [],
            "createdTime": moment,
            "modifiedTime": moment,
            "webViewLink": f"https://drive.google.com/file/d/{file_id}/view",
            "trashed": False,
            **more,
        }
        if not self.drive_of(file_id):
            self.files[file_id]["owners"] = [owner]
            self.share(file_id, {**self._share("olga", "owner"), **owner})
        self._changed(file_id)
        if wanted:
            self.expected[file_id] = Expect(name, self.readers(file_id))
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
        self.expected[file_id] = Expect(file["name"], self.readers(file_id), content=content)

    def _changed(self, file_id: str) -> None:
        log = self.logs[self.drive_of(file_id)]
        log.append({"changeType": "file", "fileId": file_id, "removed": False})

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
        self.expected[self.outside] = Expect("Private", UNKNOWN)
        for file_id, file in self.files.items():
            if file["parents"] == [self.outside]:
                self._expect(file_id)
        self.update_readers()

    def delete(self) -> None:
        self._change(self.first, trashed=True)
        del self.files[self.second]
        self.logs[""].append({"changeType": "file", "fileId": self.second, "removed": True})
        for file_id in (self.first, self.second):
            del self.expected[file_id]

    def add_sparse(self) -> None:
        file_id = self._file("Bare.txt", "nothing else known", _TEXT)
        for name in ("webViewLink", "owners", "size", "md5Checksum", "createdTime"):
            del self.files[file_id][name]
        # So it is for an account that may read the file but not share it.
        self.not_shown.add(file_id)
        self.update_readers()

    def add_odd(self) -> None:
        for kind in ("form", "shortcut", "map"):
            file_id = self._add(kind, f"{_GOOGLE}.{kind}", self.chosen, wanted=True)
            self.bytes[file_id] = b""
        closed = self._file("Closed", "export is switched off", _DOC)
        del self.bytes[closed]
        self.expected[closed] = Expect("Closed", self.readers(closed))

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return _error(403, "userRateLimitExceeded", **{"Retry-After": str(seconds)})

    def unauthorized(self) -> Answer:
        return _error(401, "authError", "Invalid Credentials")

    def _shown(self, file: dict[str, Any], fields: set[str]) -> dict[str, Any]:
        full = dict(file)
        if drive := self.drive_of(file["id"]):
            full |= {"driveId": drive, "hasAugmentedPermissions": file["id"] in self.shares}
        elif file["id"] not in self.not_shown:
            full["permissions"] = self._rows(file["id"], fields)
        return {name: value for name, value in full.items() if name in fields}

    def _rows(self, file_id: str, fields: set[str]) -> list[dict[str, Any]]:
        rows = self.permissions(file_id)
        return [{k: v for k, v in row.items() if k in fields} for row in rows]

    def _of_drive(self, drive_id: str, fields: set[str]) -> dict[str, Any]:
        return {name: value for name, value in self.drives[drive_id].items() if name in fields}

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
        check(call.query.get("orderBy") in (None, "modifiedTime", "name"), "an unknown order")
        if call.query.get("includeItemsFromAllDrives") == "true":
            check(call.query.get("supportsAllDrives") == "true", "supportsAllDrives is needed")
        fields = _fields(call.query.get("fields", ""))
        check(
            fields
            <= _FILE_FIELDS | _PERMISSION_FIELDS | {"files", "nextPageToken", "incompleteSearch"},
            "an unknown field",
        )
        below = _BELOW.fullmatch(query)
        find = _FIND.fullmatch(query)
        check(
            below is not None or find is not None or query == "trashed = false",
            f"an unknown query: {query}",
        )
        rows = [
            file
            for file in self.files.values()
            if not file["trashed"]
            and (below is None or below[1] in file["parents"])
            and (find is None or self._is_found(file, find[1]))
            and (call.query.get("corpora") == "allDrives" or below or not self.drive_of(file["id"]))
        ]
        rows.sort(key=lambda file: str(file["modifiedTime"]))
        page, following = self.paging.cut(
            query, rows, limit=size, token=call.query.get("pageToken"), main=find is None
        )
        body: dict[str, Any] = {"files": [self._shown(file, fields) for file in page]}
        body |= {"incompleteSearch": False}
        body |= {"nextPageToken": following} if following else {}
        return Answer(200, json=body)

    def _is_found(self, file: dict[str, Any], name: str | None) -> bool:
        if file["mimeType"] != _FOLDER:
            return False
        if name is None:
            return file["parents"] == [self.root]
        return str(file["name"]).lower().startswith(name.lower())

    @route("GET", "/drive/v3/changes/startPageToken", optional=("supportsAllDrives", "driveId"))
    def _start(self, call: Call) -> Answer:
        drive = call.query.get("driveId", "")
        if drive not in self.logs:
            return _error(404, "notFound")
        return Answer(200, json={"startPageToken": self._position(drive, len(self.logs[drive]))})

    def _position(self, drive: str, place: int) -> str:
        return f"{self.name}/{drive}/{place}"

    @route(
        "GET",
        "/drive/v3/changes",
        query=("pageToken",),
        optional=(
            "fields",
            "pageSize",
            "driveId",
            "includeRemoved",
            "includeCorpusRemovals",
            "supportsAllDrives",
            "includeItemsFromAllDrives",
        ),
    )
    def _changes(self, call: Call) -> Answer:
        token, size = call.query["pageToken"], int(call.query.get("pageSize", "100"))
        drive = call.query.get("driveId", "")
        owner, log_id, place = token.split("/")
        check(owner == self.name and log_id == drive, "a position of another log")
        if drive:
            check(call.query.get("includeItemsFromAllDrives") == "true", "needed with driveId")
            check(call.query.get("supportsAllDrives") == "true", "needed with driveId")
        if drive not in self.logs:
            return _error(404, "notFound")
        log, start = self.logs[drive], int(place)
        check(start <= len(log) and 1 <= size <= 1000, "an unknown position or page size")
        fields = _fields(call.query.get("fields", ""))
        known = _FILE_FIELDS | _PERMISSION_FIELDS | _DRIVE_FIELDS | _CHANGE_FIELDS
        check(fields <= known | {"changes", "nextPageToken", "newStartPageToken"}, "unknown field")
        end = min(start + size, len(log))
        rows = [self._change_row(change, fields) for change in log[start:end]]
        name = "nextPageToken" if end < len(log) else "newStartPageToken"
        return Answer(200, json={"changes": rows, name: self._position(drive, end)})

    def _change_row(self, change: dict[str, Any], fields: set[str]) -> dict[str, Any]:
        """As it is now; what is deleted is not there any more."""
        if change["changeType"] == "drive":
            if change["driveId"] not in self.drives:
                return {**change, "removed": True}
            return {**change, "removed": False, "drive": self._of_drive(change["driveId"], fields)}
        file = self.files.get(change["fileId"])
        return {**change, **({"file": self._shown(file, fields)} if file else {"removed": True})}

    @route("GET", "/drive/v3/drives", optional=("fields", "pageSize", "pageToken", "q"))
    def _drives(self, call: Call) -> Answer:
        query, size = call.query.get("q", ""), int(call.query.get("pageSize", "10"))
        check(1 <= size <= 100, "pageSize is between 1 and 100")
        name = re.fullmatch(r"name contains '((?:[^'\\]|\\.)*)'", query)
        check(not query or name is not None, f"an unknown query: {query}")
        fields = _fields(call.query.get("fields", ""))
        check(fields <= _DRIVE_FIELDS | {"drives", "nextPageToken"}, "an unknown field")
        rows = [
            self._of_drive(key, fields)
            for key, drive in self.drives.items()
            if name is None or drive["name"].lower().startswith(name[1].lower())
        ]
        page, following = self.paging.cut(
            f"drives {query}", rows, limit=size, token=call.query.get("pageToken")
        )
        more = {"nextPageToken": following} if following else {}
        return Answer(200, json={"drives": page, **more})

    @route("GET", "/drive/v3/drives/{drive}", optional=("fields",))
    def _one_drive(self, call: Call, drive: str) -> Answer:
        if drive not in self.drives:
            return _error(404, "notFound")
        fields = _fields(call.query.get("fields", ""))
        check(fields <= _DRIVE_FIELDS, "an unknown field")
        return Answer(200, json=self._of_drive(drive, fields))

    @route("GET", "/drive/v3/about", query=("fields",))
    def _about(self, call: Call) -> Answer:
        fields = _fields(call.query["fields"])
        check(fields <= {"user", "emailAddress", "permissionId"}, "an unknown field")
        user = {
            "emailAddress": self.person(self.account),
            "permissionId": self._share(self.account)["id"],
        }
        return Answer(200, json={"user": {k: v for k, v in user.items() if k in fields}})

    @route(
        "GET",
        "/drive/v3/files/{file}/permissions",
        optional=("fields", "pageSize", "pageToken", "supportsAllDrives"),
    )
    def _permissions(self, call: Call, file: str) -> Answer:
        size = int(call.query.get("pageSize", "100"))
        check(1 <= size <= 100, "pageSize is between 1 and 100")
        if file not in self.files and file not in self.drives:
            return _error(404, "notFound")
        if self.drive_of(file):
            check(call.query.get("supportsAllDrives") == "true", "supportsAllDrives is needed")
        if file in self.not_shown:
            return _error(403, "insufficientFilePermissions")
        fields = _fields(call.query.get("fields", ""))
        check(fields <= _PERMISSION_FIELDS | {"permissions", "nextPageToken"}, "an unknown field")
        page, following = self.paging.cut(
            f"permissions {file}",
            self._rows(file, fields),
            limit=min(size, 2),
            token=call.query.get("pageToken"),
        )
        more = {"nextPageToken": following} if following else {}
        return Answer(200, json={"permissions": page, **more})

    @route(
        "GET",
        "/admin/directory/v1/groups/{group}/members",
        host=_DIRECTORY,
        optional=("includeDerivedMembership", "maxResults", "pageToken", "fields"),
    )
    def _group_members(self, call: Call, group: str) -> Answer:
        check(1 <= int(call.query.get("maxResults", "200")) <= 200, "maxResults is at most 200")
        return self._people(call, "members", self.groups.get(group))

    @route(
        "GET",
        "/admin/directory/v1/users",
        host=_DIRECTORY,
        query=("domain",),
        optional=("maxResults", "pageToken", "fields"),
    )
    def _domain_users(self, call: Call) -> Answer:
        check(1 <= int(call.query.get("maxResults", "100")) <= 500, "maxResults is at most 500")
        return self._people(call, "users", self.users.get(call.query["domain"]))

    def _people(self, call: Call, name: str, rows: list[dict[str, Any]] | None) -> Answer:
        if not self.directory:
            return _error(403, "forbidden", "Not Authorized to access this resource/api")
        if rows is None:
            return _error(404, "notFound")
        page, following = self.paging.cut(
            f"{name} {call.path} {call.query.get('domain')}",
            rows,
            limit=1,
            token=call.query.get("pageToken"),
        )
        more = {"nextPageToken": following} if following else {}
        return Answer(200, json={name: page, **more})

    @route("GET", "/drive/v3/files/{file}", optional=("fields", "alt", "supportsAllDrives"))
    def _get(self, call: Call, file: str) -> Answer:
        found = self.files.get(file)
        if file in self.drives:
            found = {"id": file, "name": "Drive", "mimeType": _FOLDER, "parents": []}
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
