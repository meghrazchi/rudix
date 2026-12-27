"""A Smartsheet account in the US region: two workspaces, folders, sheets, and shares."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://developers.smartsheet.com/api/smartsheet"
_TOKEN = "https://api.smartsheet.com/2.0/token"
_FILES = "s3.amazonaws.com"
# The chosen workspace, the one that is not chosen, the folder inside the chosen one, the team.
WS, OTHER, FOLDER, TEAM = 900, 901, 910, 700
PLAN, BUDGET, VENDORS, SECRET = 101, 102, 103, 104
_COLUMNS = [
    {"id": 1, "index": 0, "title": "Task", "type": "TEXT_NUMBER", "primary": True},
    {"id": 2, "index": 1, "title": "Status", "type": "PICKLIST"},
]


class Smartsheet(Service):
    key = "smartsheet"
    docs = (
        f"{_DOCS}/guides/basics/base-url",
        f"{_DOCS}/guides/advanced-topics/scalability-options",
        f"{_DOCS}/openapi/sheets/list-sheets",
        f"{_DOCS}/openapi/sheets/getsheet",
        f"{_DOCS}/openapi/discussions/discussions-list",
        f"{_DOCS}/openapi/attachments/attachments-listonsheet",
        f"{_DOCS}/openapi/attachments/attachments-get",
        f"{_DOCS}/openapi/sharing/list-asset-shares",
        f"{_DOCS}/openapi/groups/get-group",
        f"{_DOCS}/openapi/workspaces/list-workspaces",
        f"{_DOCS}/openapi/workspaces/get-workspace-children",
        f"{_DOCS}/openapi/folders/get-folder-children",
    )
    sign_in = SignIn(
        docs=(
            f"{_DOCS}/guides/advanced-topics/oauth",
            f"{_DOCS}/openapi/tokens/tokens-getorrefresh",
        ),
        authorize_url="https://app.smartsheet.com/b/authorize",
        token_url=_TOKEN,
        scopes=("READ_SHEETS", "READ_USERS"),
        rotates=True,
        expires_in=604799,
        revoke=Revoke("DELETE", _TOKEN, "bearer", gives_back=("access",)),
    )
    api_hosts = frozenset({"api.smartsheet.com"})
    file_hosts = frozenset({_FILES})
    connect = {"region": "com"}
    settings = {"sources": [f"workspace:{WS}", f"sheet:{VENDORS}"]}
    pages = 5
    main_route = "workspace_children"
    arrives = dict.fromkeys(
        ("edit", "new", "rename", "move", "delete", "access_lost"), Arrives.next
    )
    narrows = True
    unsupported = {
        "short_limit": "Smartsheet names no wait time; its guide says to wait 60 seconds",
        "rate_limit": "a limit names no wait time, so no longer wait than 60 seconds exists",
    }

    def answer(self, call: Call) -> Answer:
        # Tokens are given back on the token address, with another method.
        if self.auth.is_revoke_call(call) and call.method == "DELETE":
            return self.auth.revoke(call)
        return super().answer(call)

    def seed(self) -> None:
        self.paging.cap = 1
        self.sheets: dict[int, dict[str, Any]] = {}
        self.places: dict[int, tuple[str, int]] = {}
        self.folders = {FOLDER: ("workspaces", WS)}
        self.shares: dict[tuple[str, int], list[dict[str, Any]]] = {}
        self.files: dict[int, dict[str, Any]] = {}
        self.broken: set[int] = set()
        self.tickets: dict[str, int] = {}
        self.last_sheet, self.last_row, self.last_file = 200, 7100, 8000
        self.workspaces = {WS: self.own("Operations"), OTHER: self.own("Private")}
        self.shares[("workspace", WS)] = [
            self._user("olga", "OWNER"),
            self._user("vera"),
            {"type": "GROUP", "groupId": TEAM, "name": "Team", "accessLevel": "VIEWER"},
        ]
        self.shares[("sheet", PLAN)] = [self._user("pat", "EDITOR")]
        invited = {"type": "USER", "email": self.person("ivy"), "accessLevel": "VIEWER"}
        self.shares[("sheet", VENDORS)] = [
            self._user("olga", "OWNER"),
            self._user("eve"),
            invited,
        ]
        self._sheet(PLAN, self.own("Plan"), ("workspaces", WS))
        self._row(PLAN, 7001, self.own("Launch"), "Open")
        self._row(PLAN, 7002, self.own("Invite guests"), "Done", parent=7001)
        self._comment(PLAN, self.own("Whole plan agreed"))
        self._comment(PLAN, self.own("Date is fixed"), row=7001)
        self.price = self._file(PLAN, "Prices.txt", self.own("Coffee 3 EUR"), row=7001)
        self._sheet(BUDGET, self.own("Budget"), ("folders", FOLDER))
        self._row(BUDGET, 7005, self.own("Travel"), self.own("900"))
        self._sheet(VENDORS, self.own("Vendors"), ("workspaces", OTHER))
        self._row(VENDORS, 7007, self.own("Printer"), self.own("Signed"))
        self._sheet(SECRET, "Secret", ("workspaces", OTHER))
        self._row(SECRET, 7009, "Secret", "not chosen")
        self.team = frozenset({self.person("gina")})
        self.space = frozenset({self.person("olga"), self.person("vera")}) | self.team
        self.vendor_readers = frozenset(self.person(n) for n in ("olga", "eve", "ivy"))
        self._expect_all()

    # -- data ------------------------------------------------------------------------

    def _user(self, name: str, level: str = "VIEWER") -> dict[str, Any]:
        number = 100 + sum(name.encode())
        return {"type": "USER", "userId": number, "email": self.person(name), "accessLevel": level}

    def _sheet(self, sheet_id: int, name: str, place: tuple[str, int]) -> None:
        self.places[sheet_id] = place
        self.sheets[sheet_id] = {
            "id": sheet_id,
            "name": name,
            "accessLevel": "VIEWER",
            "permalink": f"https://app.smartsheet.com/sheets/{self.name}{sheet_id}",
            "modifiedAt": iso(self.early()),
            "rows": [],
            "discussions": [],
            "attachments": [],
        }

    def _row(
        self, sheet: int, row_id: int, task: str, status: str, parent: int | None = None
    ) -> None:
        row: dict[str, Any] = {
            "id": row_id,
            "rowNumber": len(self.sheets[sheet]["rows"]) + 1,
            "modifiedAt": iso(self.early()),
            "cells": [
                {"columnId": 1, "value": task, "displayValue": task},
                {"columnId": 2, "value": status, "displayValue": status},
            ],
        }
        if parent:
            row["parentId"] = parent
        self.sheets[sheet]["rows"].append(row)

    def _comment(self, sheet: int, text: str, row: int | None = None) -> None:
        found = self.sheets[sheet]["discussions"]
        number = len(found) + sheet * 100
        found.append(
            {
                "id": number,
                "parentType": "ROW" if row else "SHEET",
                "parentId": row or sheet,
                "title": text[:100],
                "comments": [
                    {
                        "id": number + 5000,
                        "discussionId": number,
                        "text": text,
                        "createdAt": iso(self.early()),
                        "createdBy": {"name": "Olga", "email": self.person("olga")},
                    }
                ],
            }
        )

    def _file(
        self,
        sheet: int,
        name: str,
        text: str,
        *,
        row: int | None = None,
        size: int = 1,
        kind: str = "FILE",
    ) -> int:
        self.last_file += 1
        number = self.last_file
        entry = {
            "id": number,
            "name": name,
            "attachmentType": kind,
            "parentType": "ROW" if row else "SHEET",
            "parentId": row or sheet,
            "createdAt": iso(self.early()),
        }
        if kind == "FILE":
            entry["sizeInKb"] = size
        self.files[number] = {"sheet": sheet, "bytes": text.encode()}
        self.sheets[sheet]["attachments"].append(entry)
        return number

    # -- what Rudix must hold ---------------------------------------------------------

    def _readers(self, sheet: int) -> frozenset[str]:
        people: set[str] = set()
        shares = list(self.shares.get(("sheet", sheet), []))
        shares += self.shares.get(("workspace", self._workspace_of(sheet)), [])
        for share in shares:
            people |= self.team if share["type"] == "GROUP" else {share["email"]}
        return frozenset(people)

    def _workspace_of(self, sheet: int) -> int:
        kind, number = self.places[sheet]
        return self.folders[number][1] if kind == "folders" else number

    def _chosen(self) -> list[int]:
        return [
            sheet for sheet in self.sheets if sheet == VENDORS or self._workspace_of(sheet) == WS
        ]

    def _expect_all(self) -> None:
        self.expected = {}
        for sheet_id in self._chosen():
            self._expect(sheet_id)

    def _expect(self, sheet_id: int) -> None:
        sheet, readers = self.sheets[sheet_id], self._readers(sheet_id)
        comments = sheet["discussions"]
        about = tuple(d["comments"][0]["text"] for d in comments if d["parentType"] == "SHEET")
        self.expected[f"sheet:{sheet_id}"] = Expect(
            sheet["name"], readers, ("Columns: Task, Status", *about)
        )
        if rows := sheet["rows"]:
            first = min(rows, key=lambda row: row["id"])
            parts = [f"Status: {row['cells'][1]['value']}" for row in rows if len(row["cells"]) > 1]
            parts += [f"Under: {rows[0]['cells'][0]['value']}" for row in rows if "parentId" in row]
            parts += [d["comments"][0]["text"] for d in comments if d["parentType"] == "ROW"]
            title = f"{sheet['name']}: {first['cells'][0]['value']}"
            self.expected[f"rows:{sheet_id}:{first['id']}"] = Expect(title, readers, tuple(parts))
        for entry in sheet["attachments"]:
            name, size = entry["name"], entry.get("sizeInKb", 0)
            if entry["attachmentType"] == "FILE" and name.endswith(".txt") and size < 1000:
                content = None
                if entry["id"] not in self.broken:
                    content = self.files[entry["id"]]["bytes"]
                self.expected[f"file:{sheet_id}:{entry['id']}"] = Expect(
                    name, readers, content=content
                )

    # -- changes ---------------------------------------------------------------------

    def add_item(self, title: str, text: str) -> str:
        """A new sheet in the workspace with one discussion."""
        self.last_sheet += 1
        number = self.last_sheet
        self._sheet(number, title, ("workspaces", WS))
        self._comment(number, text)
        self._expect(number)
        return f"sheet:{number}"

    def _set(self, sheet: int, row: int, status: str) -> None:
        found = next(r for r in self.sheets[sheet]["rows"] if r["id"] == row)
        found["cells"][1].update(value=status, displayValue=status)
        found["modifiedAt"] = self.sheets[sheet]["modifiedAt"] = iso(self.tick())

    def edit(self) -> None:
        self._set(PLAN, 7001, self.own("Postponed"))
        self._expect_all()

    def rename(self) -> None:
        self.sheets[VENDORS]["name"] = self.own("Suppliers")
        self._expect_all()

    def move(self) -> None:
        """One sheet into the folder, one out of the chosen workspace."""
        self.places[PLAN] = ("folders", FOLDER)
        self.places[BUDGET] = ("workspaces", OTHER)
        self._expect_all()

    def delete(self) -> None:
        del self.sheets[BUDGET]
        self._expect_all()

    def access_lost(self) -> None:
        self.shares[("workspace", WS)].remove(self._user("vera"))
        self._expect_all()

    def restricts(self) -> str:
        return f"rows:{PLAN}:7001"

    def restrict(self) -> str:
        secret = self.own("Confidential merger")
        self._set(PLAN, 7001, secret)
        self.shares[("sheet", PLAN)] = []
        self._expect_all()
        return secret

    def add_sparse(self) -> None:
        self._sheet(150, "Sparse", ("workspaces", WS))
        for name in ("modifiedAt", "permalink", "accessLevel"):
            del self.sheets[150][name]
        self.sheets[150]["rows"].append(
            {"id": 7011, "cells": [{"columnId": 1, "value": "bare"}, {"columnId": 2}]}
        )
        self.expected["sheet:150"] = Expect("Sparse", self.space, ("Columns: Task, Status",))
        self.expected["rows:150:7011"] = Expect("Sparse: bare", self.space, ("Row: bare",))

    def add_odd(self) -> None:
        self._file(PLAN, "Huge.txt", "small in truth", size=10**9)
        self._file(PLAN, "Photo.png", "an image")
        self._file(PLAN, "Website.txt", "a link", kind="LINK")
        self.broken.add(self._file(PLAN, "Broken.txt", "cannot be downloaded"))
        self._expect_all()

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        return Answer(429, json={"errorCode": 4003, "message": "Rate limit exceeded."})

    def unauthorized(self) -> Answer:
        return Answer(401, json={"errorCode": 1003, "message": "Your Access Token has expired."})

    @staticmethod
    def _missing() -> Answer:
        return Answer(404, json={"errorCode": 1006, "message": "Not Found"})

    def _numbered(self, call: Call, rows: list[Any]) -> tuple[list[Any], dict[str, Any]]:
        size = min(int(call.query["pageSize"]), 1)
        total = max(1, -(-len(rows) // size))
        page = min(int(call.query["page"]), total)
        shown = rows[(page - 1) * size : page * size]
        facts = {"pageNumber": page, "pageSize": size, "totalPages": total}
        return shown, {**facts, "totalCount": len(rows)}

    def _keyed(
        self, call: Call, listing: str, rows: list[Any], name: str, *, main: bool = False
    ) -> Answer:
        check(int(call.query.get("maxItems", "100")) >= 100, "maxItems is at least 100")
        shown, key = self.paging.cut(
            listing, rows, limit=100, token=call.query.get("lastKey"), main=main
        )
        body: dict[str, Any] = {name: shown}
        if key:
            body["lastKey"] = key
        return Answer(200, json=body)

    @route("GET", "/2.0/sheets", query=("page", "pageSize"))
    def _list_sheets(self, call: Call) -> Answer:
        rows = [{"id": i, "name": s["name"]} for i, s in sorted(self.sheets.items())]
        size = int(call.query["pageSize"])
        page = int(call.query["page"])
        facts = {"pageNumber": page, "pageSize": size, "totalPages": -(-len(rows) // size)}
        return Answer(200, json={**facts, "data": rows[(page - 1) * size : page * size]})

    @route("GET", "/2.0/sheets/{sheet}", query=("page", "pageSize"))
    def _sheet_rows(self, call: Call, sheet: str) -> Answer:
        found = self.sheets.get(int(sheet))
        if found is None:
            return self._missing()
        shown, _ = self._numbered(call, found["rows"])
        head = {k: v for k, v in found.items() if k not in ("discussions", "attachments")}
        body = {**head, "columns": _COLUMNS, "totalRowCount": len(found["rows"]), "rows": shown}
        return Answer(200, json=body)

    @route("GET", "/2.0/sheets/{sheet}/discussions", query=("include", "page", "pageSize"))
    def _discussions(self, call: Call, sheet: str) -> Answer:
        check(call.query["include"] in ("comments", "comments,attachments"), "unknown include")
        if int(sheet) not in self.sheets:
            return self._missing()
        shown, facts = self._numbered(call, self.sheets[int(sheet)]["discussions"])
        return Answer(200, json={**facts, "data": shown})

    @route("GET", "/2.0/sheets/{sheet}/attachments", query=("page", "pageSize"))
    def _attachments(self, call: Call, sheet: str) -> Answer:
        if int(sheet) not in self.sheets:
            return self._missing()
        shown, facts = self._numbered(call, self.sheets[int(sheet)]["attachments"])
        return Answer(200, json={**facts, "data": shown})

    @route("GET", "/2.0/sheets/{sheet}/attachments/{attachment}")
    def _attachment(self, call: Call, sheet: str, attachment: str) -> Answer:
        listed = self.sheets.get(int(sheet), {}).get("attachments", [])
        entry = next((a for a in listed if a["id"] == int(attachment)), None)
        if entry is None:
            return self._missing()
        ticket = f"ticket.{self.name}.{attachment}"
        self.tickets[ticket] = int(attachment)
        url = f"https://{_FILES}/smartsheet-files/{ticket}?X-Amz-Expires=120"
        return Answer(200, json={**entry, "url": url, "urlExpiresInMillis": 120_000})

    @route(
        "GET",
        "/smartsheet-files/{ticket}",
        query=("X-Amz-Expires",),
        host=_FILES,
    )
    def _download(self, call: Call, ticket: str) -> Answer:
        check(ticket in self.tickets, "a download address nobody handed out")
        if self.tickets[ticket] in self.broken:
            return Answer(403, content=b"<Error><Code>AccessDenied</Code></Error>")
        return Answer(200, content=self.files[self.tickets[ticket]]["bytes"])

    @route(
        "GET",
        "/2.0/shares",
        query=("assetType", "assetId", "maxItems"),
        optional=("sharingInclude", "lastKey"),
    )
    def _shares(self, call: Call) -> Answer:
        check(call.query["assetType"] == "sheet", "only sheets are asked about")
        sheet = int(call.query["assetId"])
        if sheet not in self.sheets:
            return self._missing()
        include = call.query.get("sharingInclude", "ITEM")
        check(include in ("ITEM", "WORKSPACE"), "unknown sharingInclude")
        rows = [{**s, "scope": "ITEM"} for s in self.shares.get(("sheet", sheet), [])]
        if include == "WORKSPACE":
            workspace = self.shares.get(("workspace", self._workspace_of(sheet)), [])
            rows += [{**s, "scope": "WORKSPACE"} for s in workspace]
        return self._keyed(call, f"shares-{sheet}-{include}", rows, "items")

    @route("GET", "/2.0/groups/{group}")
    def _group(self, call: Call, group: str) -> Answer:
        if int(group) != TEAM:
            return self._missing()
        members = [{"id": 100 + sum(b"gina"), "email": self.person("gina")}]
        return Answer(200, json={"id": TEAM, "name": "Team", "members": members})

    @route("GET", "/2.0/workspaces", query=("maxItems",), optional=("lastKey",))
    def _list_workspaces(self, call: Call) -> Answer:
        rows = [{"id": i, "name": name} for i, name in self.workspaces.items()]
        return self._keyed(call, "workspaces", rows, "data")

    def _children(self, call: Call, place: tuple[str, int], *, main: bool) -> Answer:
        kinds = call.query["childrenResourceTypes"].split(",")
        check(set(kinds) <= {"sheets", "reports", "sights", "folders"}, "unknown child type")
        rows: list[dict[str, Any]] = [
            {"id": number, "name": "Folder", "resourceType": "folder"}
            for number, parent in self.folders.items()
            if parent == place
        ]
        rows += [
            {"id": number, "name": self.sheets[number]["name"], "resourceType": "sheet"}
            for number, where in self.places.items()
            if where == place and number in self.sheets
        ]
        return self._keyed(call, f"children-{place}", rows, "data", main=main)

    @route(
        "GET",
        "/2.0/workspaces/{workspace}/children",
        query=("childrenResourceTypes", "maxItems"),
        optional=("lastKey",),
    )
    def _workspace_children(self, call: Call, workspace: str) -> Answer:
        if int(workspace) not in self.workspaces:
            return self._missing()
        return self._children(call, ("workspaces", int(workspace)), main=int(workspace) == WS)

    @route(
        "GET",
        "/2.0/folders/{folder}/children",
        query=("childrenResourceTypes", "maxItems"),
        optional=("lastKey",),
    )
    def _folder_children(self, call: Call, folder: str) -> Answer:
        if int(folder) not in self.folders:
            return self._missing()
        return self._children(call, ("folders", int(folder)), main=False)


SIMULATION = Smartsheet
