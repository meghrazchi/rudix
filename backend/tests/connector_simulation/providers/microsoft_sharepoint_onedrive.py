"""A SharePoint site with two document libraries."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote

from tests.connector_simulation.graph import (
    GRAPH,
    GRAPH_DOCS,
    graph_error,
    microsoft_sign_in,
    stable_id,
    throttled,
)
from tests.connector_simulation.oauth import CLIENT_ID, CLIENT_SECRET, SignInServer
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_VIEW = "?view=graph-rest-1.0"
_ITEM = "/v1.0/drives/{drive}/items/{item}"
_PDF, _TEXT = "application/pdf", "text/plain"
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# The formats of ``driveitem-get-content-format`` that are used here.
_CONVERTIBLE = {_DOCX, _XLSX, "text/markdown"}
_MEGABYTE = 1024 * 1024
# The entry as Graph shows it, and who can open the file through it.
_Grant = tuple[dict[str, Any], tuple[str, ...]]
_PERSON = {"user": {"displayName": "Olga"}}


class Entra(SignInServer):
    """Gives tokens for the tenant's SharePoint host too, when the app is allowed to ask.

    ``entra/identity-platform/refresh-tokens``: a refresh token is not tied to one resource, and
    using it does not end it.
    """

    sharepoint_allowed = True

    def token(self, call: Call) -> Answer:
        scope = call.form.get("scope", "")
        if scope != f"https://{self.tag}.sharepoint.com/AllSites.Read":
            return super().token(call)
        check(call.form.get("grant_type") == "refresh_token", "only a refresh asks for a host")
        check(call.form.get("client_id") == CLIENT_ID, "client_id is wrong")
        check(call.form.get("client_secret") == CLIENT_SECRET, "client_secret is wrong")
        if not self.sharepoint_allowed or call.form.get("refresh_token") != self.refresh:
            return self._refused("invalid_grant")
        body = {"access_token": f"rest-{self.tag}", "token_type": "Bearer", "expires_in": 3599}
        return Answer(200, json={**body, "scope": scope, "refresh_token": "never-used"})


class SharePoint(Service):
    key = "microsoft-sharepoint-onedrive"
    docs = (
        f"{GRAPH_DOCS}/api/driveitem-delta{_VIEW}",
        f"{GRAPH_DOCS}/api/driveitem-get-content{_VIEW}",
        f"{GRAPH_DOCS}/api/driveitem-get-content-format{_VIEW}",
        f"{GRAPH_DOCS}/api/driveitem-list-permissions{_VIEW}",
        f"{GRAPH_DOCS}/api/drive-list{_VIEW}",
        f"{GRAPH_DOCS}/api/resources/permission{_VIEW}",
        f"{GRAPH_DOCS}/api/resources/sharepointidentityset{_VIEW}",
        f"{GRAPH_DOCS}/api/group-list-transitivemembers{_VIEW}",
        f"{GRAPH_DOCS}/api/user-list{_VIEW}",
        f"{GRAPH_DOCS}/api/organization-list{_VIEW}",
        f"{GRAPH_DOCS}/api/site-search{_VIEW}",
        f"{GRAPH_DOCS}/throttling",
        f"{GRAPH_DOCS}/json-batching",
        f"{GRAPH_DOCS}/api/resources/drive{_VIEW}",
        f"{GRAPH_DOCS}/api/resources/sitecollection{_VIEW}",
        "https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens",
        "https://learn.microsoft.com/en-us/previous-versions/office/developer/"
        "sharepoint-rest-reference/dn531432(v=office.15)",
    )
    sign_in = microsoft_sign_in(
        "common",
        (
            "offline_access",
            "Files.Read.All",
            "Sites.Read.All",
            "User.Read",
            "User.ReadBasic.All",
            "GroupMember.ReadBasic.All",
        ),
        prompt="select_account",
    )
    # With the box for groups ticked on the setup page.
    requested_scopes = list(sign_in.scopes)
    api_hosts = frozenset({"graph.microsoft.com"})
    pages = 5
    main_route = "delta"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        # A group member who left is gone at once. A folder with fewer readers is noticed, and
        # the full pass after it reads the permissions of its files.
        "access_lost": Arrives.second,
    }
    narrows = True

    def __init__(self, name: str) -> None:
        self.file_hosts = frozenset({f"{name}.sharepoint.com"})
        super().__init__(name)
        self.auth: Entra = Entra(name, self.sign_in)

    def seed(self) -> None:
        ids = [stable_id(self.name, part) for part in ("collection", "web")]
        self.site = ",".join((f"{self.name}.sharepoint.com", *ids))
        self.settings = {"site_ids": [f"site:{self.site}"]}
        self.items: dict[str, dict[str, Any]] = {}
        self.bytes: dict[str, bytes] = {}
        self.journal: list[str] = []
        self.marks: dict[str, int] = {}
        self.rounds: dict[str, tuple[list[str], int, int]] = {}
        self.links: dict[str, str] = {}
        self.seeded = False
        self.staff = ["vera", "paul"]
        # In the site group beside the staff.
        self.visitors = ["sara"]
        self.staff_id = stable_id(self.name, "staff")
        # What an administrator allowed: without it, members of groups are refused.
        self.groups_allowed = True
        # Accounts that were deleted. Files still list them, Entra does not know them.
        self.left: set[str] = set()
        # Drives the signed-in account may not open any more.
        self.closed: set[str] = set()
        # Permissions of the items that do not take those of their folder.
        self.grants: dict[str, list[_Grant]] = {}
        self.library, self.archive = (f"b!{self.name}-{part}" for part in ("docs", "archive"))
        self.roots = {drive: self._folder(drive, "root") for drive in (self.library, self.archive)}
        for root in self.roots.values():
            self.grants[root] = [
                self.person_grant("olga", "owner"),
                self.group_grant(),
                self.site_group_grant(),
                *self.grants_to_nobody(),
            ]
        self.folder = self._folder(self.library, self.own("Contracts"))
        self.grants[self.folder] = [
            self.person_grant("olga", "owner"),
            self.link_grant("users", "gustav"),
        ]
        self.first = self._file(self.library, "Handbook.pdf", "How we work", _PDF)
        self.second = self._file(self.library, "Offer.docx", "Ten chairs", _DOCX, self.folder)
        self._file(self.library, "Notes.txt", "Buy milk", _TEXT)
        self._file(self.library, "Photo.png", "an image", "image/png")
        self._file(self.archive, "Old plan.pdf", "From last year", _PDF)
        self._share()
        self.seeded = True

    # -- permissions -----------------------------------------------------------------

    def _identity(self, name: str) -> dict[str, Any]:
        user = {"id": stable_id(self.name, name), "displayName": name.title()}
        login = f"i:0#.f|membership|{self._sign_in_name(name)}"
        return {"user": user, "siteUser": {"id": "7", "loginName": login}}

    def _sign_in_name(self, name: str) -> str:
        if name == "gustav":
            return f"gustav_home.example.test#EXT#@{self.name}.example.test"
        return self.person(name)

    def person_grant(self, name: str, role: str = "read", **more: Any) -> _Grant:
        entry = {"id": f"p-{name}", "roles": [role], "grantedToV2": self._identity(name), **more}
        return entry, (name,)

    def group_grant(self, suffix: str = "") -> _Grant:
        login = f"c:0o.c|federateddirectoryclaimprovider|{self.staff_id}{suffix}"
        entry = {
            "id": "g-staff",
            "roles": ["read"],
            "grantedToV2": {
                "group": {"id": self.staff_id, "displayName": "Staff"},
                "siteUser": {"id": "9", "displayName": "Staff", "loginName": login},
            },
        }
        return entry, () if suffix else ("staff",)

    def site_group_grant(self) -> _Grant:
        site_group = {"siteGroup": {"id": "5", "displayName": "Members"}}
        return {"id": "5", "roles": ["write"], "grantedToV2": site_group}, ("members",)

    def link_grant(self, scope: str, *names: str) -> _Grant:
        entry = {
            "id": f"l-{scope}",
            "roles": ["read"],
            "link": {"scope": scope, "type": "view", "webUrl": "https://example.test/s"},
            "grantedToIdentitiesV2": [self._identity(name) for name in names],
        }
        return entry, names if scope == "users" else ()

    def grants_to_nobody(self) -> list[_Grant]:
        """Shown by Graph, but not proof that a certain person can open the file."""
        everyone = {"siteUser": {"id": "3", "loginName": "c:0(.s|true"}}
        return [
            ({"id": "3", "roles": ["read"], "grantedToV2": everyone}, ()),
            self.link_grant("organization", "ivan"),
            self.link_grant("anonymous"),
            (self.person_grant("ivan", expirationDateTime="2099-01-01T00:00:00Z")[0], ()),
        ]

    def _granted(self, item_id: str) -> list[_Grant]:
        """Its own permissions, or those of the folder above."""
        at: str | None = item_id
        while at is not None and at not in self.grants:
            at = self.items[at]["parentReference"].get("id")
        return self.grants[at] if at else []

    def _readers(self, item_id: str) -> frozenset[str]:
        """People by address. That of a guest is not proven by this tenant: only the id."""
        names = {name for _, granted in self._granted(item_id) for name in granted}
        if "members" in names:
            allowed = self.auth.sharepoint_allowed if self.seeded else True
            names = names - {"members"} | (set(self.visitors) | {"staff"} if allowed else set())
        if "staff" in names:
            names = names - {"staff"} | set(self.staff if self.groups_allowed else ())
        return frozenset(
            stable_id(self.name, name) if name == "gustav" else self.person(name) for name in names
        )

    def _share(self) -> None:
        """What Rudix must hold after permissions changed."""
        for key, want in self.expected.items():
            readers = self._readers(key.rpartition(":")[2])
            self.expected[key] = Expect(want.title, readers, content=want.content)

    def access_lost(self) -> None:
        self.staff.remove("vera")
        self.grants[self.folder] = [self.person_grant("olga", "owner")]
        self._share()

    def restricts(self) -> str:
        return self._key(self.first)

    def restrict(self) -> str:
        secret = self.own("Now a secret")
        self.grants[self.first] = [self.person_grant("olga", "owner")]
        self.bytes[self.first] = f"%PDF-1.7 {secret}".encode()
        self._change(self.first, size=len(self.bytes[self.first]))
        self._expect(self.first)
        return secret

    # -- data ------------------------------------------------------------------------

    def _add(self, drive: str, name: str, parent: str | None, **facets: Any) -> str:
        item_id = f"01{self.name.upper()}{len(self.items) + 1:06d}"
        moment = iso(self.tick() if self.seeded else self.early())
        above = {"driveId": drive, "driveType": "documentLibrary", "id": parent}
        self.items[item_id] = {
            "id": item_id,
            "name": name,
            "size": 0,
            "webUrl": f"https://{self.name}.sharepoint.com/{item_id}",
            "createdDateTime": moment,
            "lastModifiedDateTime": moment,
            "createdBy": _PERSON,
            "lastModifiedBy": _PERSON,
            "eTag": f'"{item_id},1"',
            "parentReference": {name: value for name, value in above.items() if value},
            **facets,
        }
        self.journal.append(item_id)
        return item_id

    def _folder(self, drive: str, name: str) -> str:
        parent = None if name == "root" else self.roots[drive]
        extra = {"root": {}} if name == "root" else {}
        item_id = self._add(drive, name, parent, folder={"childCount": 1}, **extra)
        self.expected[self._key(item_id)] = Expect(name, frozenset())
        return item_id

    def _file(
        self,
        drive: str,
        name: str,
        text: str,
        kind: str,
        folder: str | None = None,
        *,
        size: int | None = None,
        mark: bool = True,
    ) -> str:
        text = self.own(text) if mark else text
        content = f"%PDF-1.7 {text}".encode() if kind == _PDF else text.encode()
        if kind == _DOCX:
            content = b"PK\x03\x04" + content
        file = {"mimeType": kind, "hashes": {"quickXorHash": str(hash(text))}}
        item_id = self._add(drive, name, folder or self.roots[drive], file=file)
        self.items[item_id]["size"] = len(content) if size is None else size
        self.bytes[item_id] = content
        self._expect(item_id)
        return item_id

    def _key(self, item_id: str) -> str:
        return f"item:{self.items[item_id]['parentReference']['driveId']}:{item_id}"

    def _expect(self, item_id: str) -> None:
        item, content = self.items[item_id], self.bytes[item_id]
        kind = item["file"]["mimeType"]
        want: bytes | None = content if kind in (_PDF, _TEXT) else None
        if kind in _CONVERTIBLE:
            want = self._converted(item_id)
        self.expected[self._key(item_id)] = Expect(
            item["name"], self._readers(item_id), content=want
        )

    def _converted(self, item_id: str) -> bytes:
        return b"%PDF-1.7 converted " + self.bytes[item_id]

    def _change(self, item_id: str, **values: Any) -> None:
        item = self.items[item_id]
        version = int(item["eTag"].split(",")[1].strip('"')) + 1
        item.update(values, lastModifiedDateTime=iso(self.tick()), eTag=f'"{item_id},{version}"')
        # The folder of a changed file comes with it.
        self.journal += [item["parentReference"]["id"], item_id]

    def add_item(self, title: str, text: str) -> str:
        return self._key(self._file(self.library, f"{title}.txt", text, _TEXT, mark=False))

    def new(self) -> None:
        super().new()
        self._file(self.archive, "Another.docx", "in the archive", _DOCX)

    def edit(self) -> None:
        for item_id, content in (
            (self.first, f"%PDF-1.7 {self.own('How we work now')}".encode()),
            (self.second, b"PK\x03\x04" + self.own("Twelve chairs").encode()),
        ):
            self.bytes[item_id] = content
            self._change(item_id, size=len(content))
            self._expect(item_id)

    def rename(self) -> None:
        self._change(self.first, name=self.own("Guide.pdf"))
        self._expect(self.first)

    def move(self) -> None:
        parent = {**self.items[self.first]["parentReference"], "id": self.folder}
        self._change(self.first, parentReference=parent)
        self._expect(self.first)

    def delete(self) -> None:
        for item_id in (self.first, self.second):
            del self.expected[self._key(item_id)]
            old = self.items[item_id]
            self.items[item_id] = {
                "id": item_id,
                "parentReference": old["parentReference"],
                "deleted": {"state": "deleted"},
            }
            self.journal.append(item_id)

    def add_sparse(self) -> None:
        item_id = self._file(self.library, "Bare.txt", "nothing else known", _TEXT)
        for name in ("webUrl", "createdBy", "lastModifiedBy", "eTag", "size"):
            del self.items[item_id][name]

    def add_odd(self) -> None:
        too_large = self._file(self.library, "Film.pdf", "never read", _PDF, size=300 * _MEGABYTE)
        table = self._file(self.library, "Big.xlsx", "never read", _XLSX, size=3 * _MEGABYTE)
        for item_id in (too_large, table):
            self.expected[self._key(item_id)] = Expect(
                self.items[item_id]["name"], self._readers(item_id)
            )
        # Too large for a conversion, but Rudix can read this format itself.
        long = self._file(self.library, "Long.docx", "read as it is", _DOCX, size=3 * _MEGABYTE)
        readers = self._readers(long)
        self.expected[self._key(long)] = Expect("Long.docx", readers, content=self.bytes[long])
        lost = self._file(self.library, "Lost.txt", "cannot be downloaded", _TEXT)
        del self.bytes[lost]
        self.expected[self._key(lost)] = Expect("Lost.txt", readers)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return throttled(seconds)

    def unauthorized(self) -> Answer:
        return graph_error(401, "InvalidAuthenticationToken")

    def _known(self, drive: str, item_id: str) -> dict[str, Any] | None:
        item = self.items.get(item_id)
        same = item is not None and item["parentReference"]["driveId"] == drive
        if drive in self.closed:
            return None
        return item if same and "deleted" not in item else None

    @route("GET", "/v1.0/sites/{site}/drives", optional=("$select", "$top", "$skipToken"))
    def _drives(self, call: Call, site: str) -> Answer:
        check(site == self.site, "a site of somebody else")
        drives = [
            {"id": drive, "name": name, "driveType": "documentLibrary"}
            for drive, name in ((self.library, "Documents"), (self.archive, "Archive"))
        ]
        return Answer(200, json={"value": drives})

    @route("GET", "/v1.0/drives/{drive}/root/delta", optional=("$top", "$select", "token"))
    def _delta(self, call: Call, drive: str) -> Answer:
        check(drive in self.roots, "a drive of somebody else")
        if drive in self.closed:
            return graph_error(403, "accessDenied")
        token = call.query.get("token")
        if token in self.rounds:
            rows, mark, size = self.rounds[token]
        else:
            check(token is None or token in self.marks, "a token nobody handed out")
            size = int(call.query.get("$top", "200"))
            check(size >= 1, "$top is at least 1")
            changed = self.journal[self.marks[token] :] if token else list(self.items)
            rows = [
                item_id
                for item_id in dict.fromkeys(changed)
                if self.items[item_id]["parentReference"]["driveId"] == drive
                and (token or "deleted" not in self.items[item_id])
            ]
            mark = len(self.journal)
        cut = self.paging.cut(
            f"{drive} {mark} {rows}", rows, limit=size, token=self.links.get(token or ""), main=True
        )
        page, following = cut
        base = f"{GRAPH}{call.request.url.raw_path.decode().split('?')[0]}?token="
        body: dict[str, Any] = {"value": [self._shown(item_id) for item_id in page]}
        if following:
            link = f"next-{following}".replace("=", "")
            self.links[link] = following
            self.rounds[link] = (rows, mark, size)
            body["@odata.nextLink"] = base + link
        else:
            place = f"mark-{self.name}-{len(self.marks) + 1}"
            self.marks[place] = mark
            body["@odata.deltaLink"] = base + place
        return Answer(200, json=body)

    def _shown(self, item_id: str) -> dict[str, Any]:
        """Without ``cTag`` and the path of the parent, which a delta leaves out."""
        return self.items[item_id]

    @route("GET", _ITEM, optional=("$select", "$expand"))
    def _item(self, call: Call, drive: str, item: str) -> Answer:
        found = self._known(drive, item)
        return Answer(200, json=found) if found else graph_error(404, "itemNotFound")

    @route("POST", "/v1.0/$batch")
    def _batch(self, call: Call) -> Answer:
        """Only the permissions of files are asked for this way."""
        requests = call.json["requests"]
        check(1 <= len(requests) <= 20, "a batch takes at most 20 requests")
        check(len({row["id"] for row in requests}) == len(requests), "ids must be unique")
        responses = []
        for row in requests:
            match = re.fullmatch(r"/drives/([^/]+)/items/([^/]+)/permissions", row["url"])
            check(match is not None and row["method"] == "GET", "not a documented request")
            assert match is not None
            answer = self._permissions(call, unquote(match[1]), unquote(match[2]))
            responses.append({"id": row["id"], "status": answer.status_code, "body": answer.json()})
        return Answer(200, json={"responses": responses[::-1]})

    @route("GET", "/v1.0/drives/{drive}", query=("$select",))
    def _drive(self, call: Call, drive: str) -> Answer:
        check("sharepointIds" in call.query["$select"], "sharepointIds must be selected")
        check(drive in self.roots, "a drive of somebody else")
        address = f"https://{self.name}.sharepoint.com/sites/office"
        return Answer(200, json={"id": drive, "sharepointIds": {"siteUrl": address}})

    @route("GET", "/v1.0/sites/root", optional=("$select",))
    def _root_site(self, call: Call) -> Answer:
        return Answer(
            200, json={"siteCollection": {"hostname": f"{self.name}.sharepoint.com", "root": {}}}
        )

    @route("GET", "/sites/office/_api/web/sitegroups({number})/users", optional=("$select",))
    def _site_group(self, call: Call, number: str) -> Answer:
        check(call.host == f"{self.name}.sharepoint.com", "only SharePoint has this address")
        check(call.headers.get("authorization") == f"Bearer rest-{self.name}", "a wrong token")
        check(number == "5", "an unknown site group")
        claim = "c:0o.c|federateddirectoryclaimprovider|"
        old = {"PrincipalType": 1, "LoginName": f"i:0#.f|membership|{self.person('ivan')}"}
        rows: list[dict[str, Any]] = [
            *({**old, "AadObjectId": self._entra_id(name)} for name in self.visitors),
            {"PrincipalType": 4, "LoginName": f"{claim}{self.staff_id}"},
            # Nobody: only the owners of a group, everyone, and a name without an account.
            {"PrincipalType": 4, "LoginName": f"{claim}{stable_id(self.name, 'other')}_o"},
            {"PrincipalType": 4, "LoginName": "c:0(.s|true"},
            old,
        ]
        return Answer(200, json={"value": rows})

    def _entra_id(self, name: str) -> dict[str, str]:
        issuer = "urn:federation:microsoftonline"
        return {"NameId": stable_id(self.name, name), "NameIdIssuer": issuer}

    @route("GET", f"{_ITEM}/permissions", optional=("$select",))
    def _permissions(self, call: Call, drive: str, item: str) -> Answer:
        if self._known(drive, item) is None:
            return graph_error(404, "itemNotFound")
        return Answer(200, json={"value": [entry for entry, _ in self._granted(item)]})

    @route("GET", "/v1.0/sites", query=("search",))
    def _search(self, call: Call) -> Answer:
        found = [
            {"id": self.site, "displayName": self.own("Office"), "webUrl": "https://example.test"}
        ]
        return Answer(200, json={"value": found})

    @route("GET", "/v1.0/me/drives", optional=("$select", "$top", "$skipToken"))
    def _my_drives(self, call: Call) -> Answer:
        drive = {"id": f"b!{self.name}-mine", "name": "OneDrive", "driveType": "business"}
        return Answer(200, json={"value": [drive]})

    @route("GET", "/v1.0/organization", optional=("$select",))
    def _organization(self, call: Call) -> Answer:
        domains = [{"name": f"{self.name}.example.test", "isDefault": True}]
        tenant = {"id": stable_id(self.name, "tenant"), "verifiedDomains": domains}
        return Answer(200, json={"value": [tenant]})

    def _user(self, name: str) -> dict[str, Any]:
        return {
            "id": stable_id(self.name, name),
            "mail": self.person(name),
            "userPrincipalName": self._sign_in_name(name),
        }

    @route("GET", "/v1.0/users", query=("$filter",), optional=("$select", "$top"))
    def _users(self, call: Call) -> Answer:
        match = re.fullmatch(r"id in \(('[^']+'(?:,'[^']+')*)\)", call.query["$filter"])
        check(match is not None, "an unknown filter")
        assert match is not None
        wanted = match[1].replace("'", "").split(",")
        check(len(wanted) <= 15, "at most 15 values in a filter")
        people = [self._user(name) for name in ("olga", "vera", "paul", "gustav", "ivan", "sara")]
        gone = {stable_id(self.name, name) for name in self.left}
        rows = [row for row in people if row["id"] in wanted and row["id"] not in gone]
        return Answer(200, json={"value": rows})

    @route(
        "GET",
        "/v1.0/groups/{group}/transitiveMembers/microsoft.graph.user",
        query=("$count",),
        optional=("$select", "$top"),
    )
    def _members(self, call: Call, group: str) -> Answer:
        check(call.headers.get("consistencylevel") == "eventual", "a cast needs ConsistencyLevel")
        check(1 <= int(call.query.get("$top", "100")) <= 999, "$top is 1 to 999")
        if not self.groups_allowed:
            return graph_error(403, "Authorization_RequestDenied")
        check(group == self.staff_id, "a group of somebody else")
        return Answer(200, json={"value": [self._user(name) for name in self.staff]})

    @route("GET", f"{_ITEM}/content", optional=("format",))
    def _content(self, call: Call, drive: str, item: str) -> Answer:
        found = self._known(drive, item)
        if found is None or item not in self.bytes:
            return graph_error(404, "itemNotFound")
        wanted = call.query.get("format", "")
        if wanted:
            check(wanted == "pdf", "an unknown format")
            check(found["file"]["mimeType"] in _CONVERTIBLE, "this file has no conversion to PDF")
            check(found["size"] <= 2 * _MEGABYTE, "conversion takes files up to 2 MB")
        ticket = f"tempauth.{self.name}.{item}.{wanted}"
        place = f"https://{self.name}.sharepoint.com/_layouts/15/download.aspx?tempauth={ticket}"
        return Answer(302, headers={"location": place})

    @route("GET", "/_layouts/15/download.aspx", query=("tempauth",))
    def _download(self, call: Call) -> Answer:
        name, item, wanted = call.query["tempauth"].removeprefix("tempauth.").split(".")
        check(name == self.name, "an address nobody handed out")
        return Answer(200, content=self._converted(item) if wanted else self.bytes[item])


SIMULATION = SharePoint
