"""A SharePoint site with two document libraries."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.graph import (
    GRAPH,
    GRAPH_DOCS,
    graph_error,
    microsoft_sign_in,
    stable_id,
    throttled,
)
from tests.connector_simulation.service import NOT_REPORTED, Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_VIEW = "?view=graph-rest-1.0"
_ITEM = "/v1.0/drives/{drive}/items/{item}"
_PDF, _TEXT = "application/pdf", "text/plain"
_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# The formats of ``driveitem-get-content-format`` that are used here.
_CONVERTIBLE = {_DOCX, _XLSX, "text/markdown"}
_MEGABYTE = 1024 * 1024
_PERSON = {"user": {"displayName": "Olga"}}


class SharePoint(Service):
    key = "microsoft-sharepoint-onedrive"
    docs = (
        f"{GRAPH_DOCS}/api/driveitem-delta{_VIEW}",
        f"{GRAPH_DOCS}/api/driveitem-get-content{_VIEW}",
        f"{GRAPH_DOCS}/api/driveitem-get-content-format{_VIEW}",
        f"{GRAPH_DOCS}/api/driveitem-list-permissions{_VIEW}",
        f"{GRAPH_DOCS}/api/drive-list{_VIEW}",
        f"{GRAPH_DOCS}/throttling",
    )
    sign_in = microsoft_sign_in(
        "common", ("offline_access", "Files.Read.All", "Sites.Read.All"), prompt="select_account"
    )
    api_hosts = frozenset({"graph.microsoft.com"})
    pages = 5
    main_route = "delta"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
    }
    unsupported = {"access_lost": "the connector does not report who may open a file"}

    def __init__(self, name: str) -> None:
        self.file_hosts = frozenset({f"{name}.sharepoint.com"})
        super().__init__(name)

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
        self.library, self.archive = (f"b!{self.name}-{part}" for part in ("docs", "archive"))
        self.roots = {drive: self._folder(drive, "root") for drive in (self.library, self.archive)}
        self.folder = self._folder(self.library, self.own("Contracts"))
        self.first = self._file(self.library, "Handbook.pdf", "How we work", _PDF)
        self.second = self._file(self.library, "Offer.docx", "Ten chairs", _DOCX, self.folder)
        self._file(self.library, "Notes.txt", "Buy milk", _TEXT)
        self._file(self.library, "Photo.png", "an image", "image/png")
        self._file(self.archive, "Old plan.pdf", "From last year", _PDF)
        self.seeded = True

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
        self.expected[self._key(item_id)] = Expect(name, NOT_REPORTED)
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
        self.expected[self._key(item_id)] = Expect(item["name"], NOT_REPORTED, content=want)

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
            self.expected[self._key(item_id)] = Expect(self.items[item_id]["name"], NOT_REPORTED)
        # Too large for a conversion, but Rudix can read this format itself.
        long = self._file(self.library, "Long.docx", "read as it is", _DOCX, size=3 * _MEGABYTE)
        self.expected[self._key(long)] = Expect("Long.docx", NOT_REPORTED, content=self.bytes[long])
        lost = self._file(self.library, "Lost.txt", "cannot be downloaded", _TEXT)
        del self.bytes[lost]
        self.expected[self._key(lost)] = Expect("Lost.txt", NOT_REPORTED)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return throttled(seconds)

    def unauthorized(self) -> Answer:
        return graph_error(401, "InvalidAuthenticationToken")

    def _known(self, drive: str, item_id: str) -> dict[str, Any] | None:
        item = self.items.get(item_id)
        same = item is not None and item["parentReference"]["driveId"] == drive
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

    @route("GET", f"{_ITEM}/permissions", optional=("$select",))
    def _permissions(self, call: Call, drive: str, item: str) -> Answer:
        if self._known(drive, item) is None:
            return graph_error(404, "itemNotFound")
        user = {"user": {"id": stable_id(self.name, "olga"), "displayName": "Olga"}}
        entry = {"id": "1", "roles": ["owner"], "grantedToV2": user}
        return Answer(200, json={"value": [entry]})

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
