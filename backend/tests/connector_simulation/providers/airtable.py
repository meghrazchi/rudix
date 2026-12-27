"""An Airtable workspace on the Team plan, with three bases of which two are shared."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://airtable.com/developers/web/api"
FILES = "v5.airtableusercontent.com"


def aid(kind: str, number: int) -> str:
    """An id as Airtable writes them: three letters and fourteen characters."""
    return f"{kind}{number:014d}"


PROJECTS, STAFF, PRIVATE = aid("app", 1), aid("app", 2), aid("app", 9)
TASKS, NOTES, POLICIES = aid("tbl", 1), aid("tbl", 2), aid("tbl", 3)
GROUP = aid("ugp", 1)
# Fields of the table Tasks.
NAME, TEXT, STATUS, LINK, DOCS, LEFT, URLS, EDITED, WAIT = (aid("fld", n) for n in range(1, 10))
# Fields of the tables Notes and Policies.
NOTE, RULE, RULE_TEXT = aid("fld", 20), aid("fld", 30), aid("fld", 31)
_DENIED = {"type": "INVALID_PERMISSIONS_OR_MODEL_NOT_FOUND", "message": "simulated"}


def _field(field_id: str, name: str, kind: str, **options: Any) -> dict[str, Any]:
    return {"id": field_id, "name": name, "type": kind, **({"options": options} if options else {})}


class Airtable(Service):
    key = "airtable"
    docs = (
        *(
            f"{_API}/{page}"
            for page in (
                *("list-bases", "get-base-collaborators", "get-base-schema", "list-records"),
                *("get-record", "list-comments", "get-user-group", "field-model", "rate-limits"),
                *("errors", "scopes"),
            )
        ),
        "https://support.airtable.com/docs/airtable-attachment-url-behavior",
        "https://support.airtable.com/docs/managing-api-call-limits-in-airtable",
    )
    sign_in = SignIn(
        docs=(f"{_API}/oauth-reference",),
        authorize_url="https://airtable.com/oauth2/v1/authorize",
        token_url="https://airtable.com/oauth2/v1/token",
        scopes=(
            *("data.records:read", "data.recordComments:read"),
            *("schema.bases:read", "workspacesAndBases:read"),
        ),
        pkce=True,
        client_auth="basic",
        rotates=True,
        answer=lambda: {
            "refresh_expires_in": 5184000,
            "scope": "data.records:read data.recordComments:read "
            "schema.bases:read workspacesAndBases:read",
        },
    )
    api_hosts = frozenset({"api.airtable.com"})
    file_hosts = frozenset({FILES})
    settings = {"base_ids": [PROJECTS, STAFF]}
    pages = 5
    main_route = "records"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        # A listing does not show what is gone; the run after the next is a full pass.
        "delete": Arrives.second,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "move": "a record cannot move to another table or base; Airtable copies and deletes it",
        "short_limit": "Airtable names no time: every limit takes 30 seconds",
    }
    # The monthly limit; the API does not say when it ends.
    long_wait = 3600

    def seed(self) -> None:
        self.number = 100
        self.answers = 0
        self.broken: set[str] = set()
        self.bytes: dict[str, bytes] = {}
        self.tickets: dict[str, str] = {}
        self.group_scope = False
        self.bases: dict[str, dict[str, Any]] = {
            PROJECTS: {"name": self.own("Projects"), "level": "read", "tables": [TASKS, NOTES]},
            STAFF: {"name": self.own("Staff"), "level": "create", "tables": [POLICIES]},
        }
        self.tables: dict[str, dict[str, Any]] = {
            TASKS: {
                "name": "Tasks",
                "fields": [
                    _field(NAME, "Name", "singleLineText"),
                    _field(TEXT, "Text", "multilineText"),
                    _field(STATUS, "Status", "singleSelect", choices=[]),
                    _field(LINK, "Belongs to", "multipleRecordLinks", linkedTableId=NOTES),
                    _field(DOCS, "Documents", "multipleAttachments", isReversed=False),
                    _field(
                        *(LEFT, "Seconds left", "formula"),
                        formula="DATETIME_DIFF(NOW(), CREATED_TIME())",
                        isValid=True,
                        referencedFieldIds=[],
                        result={"type": "number"},
                    ),
                    _field(
                        *(URLS, "First file", "formula"),
                        formula=f"{{{DOCS}}} & ''",
                        isValid=True,
                        referencedFieldIds=[DOCS],
                        result={"type": "singleLineText"},
                    ),
                    _field(EDITED, "Edited", "lastModifiedTime", isValid=True),
                    _field(
                        *(WAIT, "Waiting", "rollup"),
                        isValid=True,
                        referencedFieldIds=[LEFT],
                        result={"type": "number"},
                    ),
                ],
            },
            NOTES: {"name": "Notes", "fields": [_field(NOTE, "Note", "singleLineText")]},
            POLICIES: {
                "name": "Policies",
                "fields": [
                    _field(RULE, "Rule", "singleLineText"),
                    _field(RULE_TEXT, "Text", "richText"),
                ],
            },
        }
        self.people: dict[str, dict[str, Any]] = {
            PROJECTS: self._people(ben="edit", nora="none", petra="permissionSetOnly"),
            STAFF: self._people(cora="read"),
        }
        self.people[PROJECTS]["groupCollaborators"]["baseCollaborators"] = [
            {"groupId": GROUP, "name": "Team", "permissionLevel": "edit"}
        ]
        # Everybody in the workspace works in every base of it.
        olga = self.person("olga")
        self.readers = {
            PROJECTS: frozenset({olga, self.person("ben")}),
            STAFF: frozenset({olga, self.person("cora")}),
        }
        self.records: dict[str, dict[str, Any]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.first = self._record(TASKS, {NAME: "Launch plan", TEXT: self.own("Starts in May")})
        self.second = self._record(
            TASKS, {NAME: self.own("Budget"), TEXT: "Up to 9000", STATUS: "Open"}
        )
        self.third = self._record(TASKS, {NAME: "Contract", TEXT: self.own("Signed by both")})
        self._comment(self.third, self.own("Please check page two"))
        self.file = self._file(self.third, "Contract.txt", self.own("Paragraph one"))
        self._file(self.third, "Photo.png", "an image")
        self.note = self._record(NOTES, {NOTE: self.own("Spring")})
        self.records[self.first]["fields"][LINK] = [self.note]
        self.rule = self._record(POLICIES, {RULE: self.own("Holidays"), RULE_TEXT: "**30** days"})
        # New tables start with rows nobody filled in.
        self._record(TASKS, {})
        self._write_down()

    # -- data ------------------------------------------------------------------------

    def _people(self, **levels: str) -> dict[str, Any]:
        def entry(name: str, level: str) -> dict[str, Any]:
            return {
                "userId": self._user(name),
                "email": self.person(name),
                "permissionLevel": level,
                "grantedByUserId": self._user("olga"),
                "createdTime": millis(self.now),
            }

        return {
            "individualCollaborators": {
                "baseCollaborators": [entry(name, level) for name, level in levels.items()],
                "workspaceCollaborators": [entry("olga", "owner")],
            },
            "groupCollaborators": {"baseCollaborators": [], "workspaceCollaborators": []},
        }

    @staticmethod
    def _user(name: str) -> str:
        return aid("usr", sum(name.encode()))

    def _next(self) -> int:
        self.number += 1
        return self.number

    def _moment(self) -> datetime:
        return self.tick() if hasattr(self, "rule") else self.early()

    def _record(self, table: str, values: dict[str, Any]) -> str:
        record = aid("rec", self._next())
        self.records[record] = {
            "id": record,
            "table": table,
            "createdTime": millis(self._moment()),
            "fields": values,
        }
        return record

    def _comment(self, record: str, text: str) -> None:
        olga = self._user("olga")
        self.comments.setdefault(record, []).append(
            {
                "id": aid("com", self._next()),
                "author": {"id": olga, "email": self.person("olga"), "name": "Olga"},
                "text": f"@[{olga}] {text}",
                "mentioned": {
                    olga: {
                        "id": olga,
                        "type": "user",
                        "displayName": "Olga",
                        "email": self.person("olga"),
                    }
                },
                "createdTime": millis(self._moment()),
                "lastUpdatedTime": None,
            }
        )

    def _file(self, record: str, name: str, text: str, *, size: int | None = None) -> str:
        file = aid("att", self._next())
        self.bytes[file] = text.encode()
        self.records[record]["fields"].setdefault(DOCS, []).append(
            {
                "id": file,
                "filename": name,
                "type": "text/plain",
                "size": len(text.encode()) if size is None else size,
            }
        )
        return file

    def base_of(self, record: str) -> str:
        table = self.records[record]["table"]
        return next(base for base, about in self.bases.items() if table in about["tables"])

    def item(self, record: str) -> str:
        return f"record:{self.base_of(record)}:{self.records[record]['table']}:{record}"

    def _write_down(self) -> None:
        """``expected`` from the data: one document per filled row and per wanted file."""
        self.expected.clear()
        for record, entry in self.records.items():
            base, values = self.base_of(record), entry["fields"]
            primary = self.tables[entry["table"]]["fields"][0]["id"]
            words = [str(value) for value in values.values() if isinstance(value, str)]
            if not words:
                continue
            said = [c["text"].split("] ", 1)[1] for c in self.comments.get(record, [])]
            linked = [self.records[r]["fields"][NOTE] for r in values.get(LINK, [])]
            about = (self.bases[base]["name"], self.tables[entry["table"]]["name"])
            title = " ".join(values.get(primary, "").split()) or f"Record {record}"
            self.expected[self.item(record)] = Expect(
                title, self.readers[base], text=(*about, *words, *said, *linked)
            )
            for file in values.get(DOCS, []):
                if file["filename"].endswith(".txt") and 0 < file["size"] < 10**6:
                    lost = file["id"] in self.broken
                    self.expected[f"file:{self.item(record)[7:]}:{file['id']}"] = Expect(
                        file["filename"],
                        self.readers[base],
                        content=None if lost else self.bytes[file["id"]],
                    )

    # -- events ----------------------------------------------------------------------

    def add_item(self, title: str, text: str) -> str:
        record = self._record(TASKS, {NAME: title, TEXT: text})
        self._write_down()
        return self.item(record)

    def edit(self) -> None:
        self.records[self.first]["fields"][TEXT] = self.own("Starts in June")
        self._comment(self.second, self.own("Approved"))
        self._write_down()

    def rename(self) -> None:
        self.records[self.first]["fields"][NAME] = "Launch plan, second try"
        # The name of a linked record is part of the text of the first one.
        self.records[self.note]["fields"][NOTE] = self.own("Summer")
        self._write_down()

    def delete(self) -> None:
        del self.records[self.third]
        self._write_down()

    def access_lost(self) -> None:
        self.people[PROJECTS]["individualCollaborators"]["baseCollaborators"] = []
        self.readers[PROJECTS] = frozenset({self.person("olga")})
        self._write_down()

    def add_sparse(self) -> None:
        record = self._record(TASKS, {TEXT: "a row without a name"})
        self.records[record]["createdTime"] = None
        self._write_down()

    def add_odd(self) -> None:
        self._file(self.second, "Huge.txt", "small in truth", size=10**12)
        self._file(self.second, "Empty.txt", "", size=0)
        self.broken.add(self._file(self.second, "Broken.txt", "cannot be downloaded"))
        self._write_down()

    # -- API ---------------------------------------------------------------------------

    def unauthorized(self) -> Answer:
        return Answer(401, json={"error": {"type": "AUTHENTICATION_REQUIRED", "message": "x"}})

    def rate_limited(self, seconds: int) -> Answer:
        code = "PUBLIC_API_BILLING_LIMIT_EXCEEDED" if seconds > 600 else "RATE_LIMIT_REACHED"
        return Answer(429, json={"errors": [{"error": code, "message": "simulated"}]})

    @staticmethod
    def denied() -> Answer:
        return Answer(403, json={"error": _DENIED})

    @route("GET", "/v0/meta/bases", optional=("offset",))
    def _bases(self, call: Call) -> Answer:
        rows = [
            {"id": base, "name": about["name"], "permissionLevel": about["level"]}
            for base, about in self.bases.items()
        ]
        rows.append({"id": PRIVATE, "name": "Interface", "permissionLevel": "interfaceOnly"})
        shown, following = self.paging.cut(
            "bases", rows, limit=1000, token=call.query.get("offset")
        )
        return Answer(200, json={"bases": shown, **({"offset": following} if following else {})})

    @route("GET", "/v0/meta/bases/{base}", optional=("include[]",))
    def _about(self, call: Call, base: str) -> Answer:
        if base not in self.bases:
            return self.denied()
        wanted = set(call.query.get("include[]", "").split(",")) - {""}
        check(wanted <= {"collaborators", "inviteLinks", "interfaces"}, "an unknown part")
        about = self.bases[base]
        body = {
            "id": base,
            "name": about["name"],
            "createdTime": millis(self.now),
            "permissionLevel": about["level"],
            "workspaceId": aid("wsp", 1),
        }
        return Answer(200, json={**body, **(self.people[base] if wanted else {})})

    @route("GET", "/v0/meta/bases/{base}/tables")
    def _schema(self, call: Call, base: str) -> Answer:
        if base not in self.bases:
            return self.denied()
        tables = [
            {
                "id": table,
                "name": self.tables[table]["name"],
                "primaryFieldId": self.tables[table]["fields"][0]["id"],
                "fields": self.tables[table]["fields"],
                "views": [],
            }
            for table in self.bases[base]["tables"]
        ]
        return Answer(200, json={"tables": tables})

    @route("GET", "/v0/meta/groups/{group}")
    def _group(self, call: Call, group: str) -> Answer:
        if group != GROUP or not self.group_scope:
            return self.denied()
        gina = {"userId": self._user("gina"), "email": self.person("gina"), "role": "member"}
        return Answer(200, json={"id": group, "name": "Team", "members": [gina]})

    def _shown(self, record: str, wanted: set[str] | None, *, as_text: bool) -> dict[str, Any]:
        entry = self.records[record]
        self.answers += 1
        values = dict(entry["fields"])
        if entry["table"] == TASKS and values:
            values[LEFT] = values[WAIT] = 1000 + self.answers
            values[EDITED] = millis(self.now)
        if DOCS in values:
            values[DOCS] = [{**f, "url": self._ticket(f["id"])} for f in values[DOCS]]
            values[URLS] = f"{values[DOCS][0]['filename']} ({values[DOCS][0]['url']})"
        if as_text:
            values = {name: self._as_text(value) for name, value in values.items()}
        return {
            "id": record,
            "createdTime": entry["createdTime"],
            "fields": {k: v for k, v in values.items() if wanted is None or k in wanted},
        }

    def _as_text(self, value: Any) -> str:
        if not isinstance(value, list):
            return str(value)
        return ", ".join(
            f"{one['filename']} ({one['url']})"
            if isinstance(one, dict)
            else self.records[one]["fields"][NOTE]
            for one in value
        )

    def _ticket(self, file: str) -> str:
        """Signed anew in every answer."""
        ticket = f"ticket.{self.name}.{len(self.tickets)}"
        self.tickets[ticket] = file
        return f"https://{FILES}/v3/u/{ticket}/{file}"

    @staticmethod
    def _as_text_wanted(wanted: dict[str, Any]) -> bool:
        check(wanted.get("cellFormat", "json") in {"json", "string"}, "an unknown cellFormat")
        as_text = wanted.get("cellFormat") == "string"
        if as_text:
            check(wanted.get("timeZone") == "utc", "string needs a documented time zone")
            check(wanted.get("userLocale") == "en-gb", "string needs a documented locale")
        return as_text

    @route("POST", "/v0/{base}/{table}/listRecords")
    def _records(self, call: Call, base: str, table: str) -> Answer:
        body = dict(call.json)
        known = {
            *("cellFormat", "timeZone", "userLocale", "pageSize", "offset", "fields"),
            *("returnFieldsByFieldId", "recordMetadata"),
        }
        check(set(body) <= known, f"unknown parameters {sorted(set(body) - known)}")
        check(1 <= body.get("pageSize", 100) <= 100, "pageSize is at most 100")
        check(body.get("returnFieldsByFieldId") is True, "ids are asked for, so names are wrong")
        check(body.get("recordMetadata", ["commentCount"]) == ["commentCount"], "unknown metadata")
        if base not in self.bases or table not in self.bases[base]["tables"]:
            return self.denied()
        fields = {field["id"] for field in self.tables[table]["fields"]}
        wanted = set(body.get("fields", fields))
        if not wanted <= fields:
            return Answer(422, json={"error": {"type": "UNKNOWN_FIELD_NAME", "message": "x"}})
        rows = [record for record, entry in self.records.items() if entry["table"] == table]
        part = "text" if body.get("cellFormat") == "string" else "values"
        shown, following = self.paging.cut(
            f"{table}-{part}",
            rows,
            limit=body.get("pageSize", 100),
            token=body.get("offset"),
            main=table == TASKS and part == "text",
        )
        as_text = self._as_text_wanted(body)
        records = [self._shown(record, wanted, as_text=as_text) for record in shown]
        if "recordMetadata" in body:
            for record in records:
                record["commentCount"] = len(self.comments.get(record["id"], []))
        more = {"offset": following} if following else {}
        return Answer(200, json={"records": records, **more})

    @route(
        "GET",
        "/v0/{base}/{table}/{record}",
        optional=("cellFormat", "timeZone", "userLocale", "returnFieldsByFieldId"),
    )
    def _one_record(self, call: Call, base: str, table: str, record: str) -> Answer:
        check(call.query.get("returnFieldsByFieldId") == "true", "ids are asked for")
        if record not in self.records or self.base_of(record) != base:
            return self.denied()
        as_text = self._as_text_wanted(dict(call.query))
        return Answer(200, json=self._shown(record, None, as_text=as_text))

    @route("GET", "/v0/{base}/{table}/{record}/comments", optional=("pageSize", "offset"))
    def _comments(self, call: Call, base: str, table: str, record: str) -> Answer:
        limit = int(call.query.get("pageSize", "100"))
        check(1 <= limit <= 100, "pageSize is at most 100")
        if record not in self.records or self.base_of(record) != base:
            return self.denied()
        rows = list(reversed(self.comments.get(record, [])))
        shown, following = self.paging.cut(
            f"comments-{record}", rows, limit=limit, token=call.query.get("offset")
        )
        return Answer(200, json={"comments": shown, "offset": following})

    @route("GET", "/v3/u/{ticket}/{file}", host=FILES)
    def _download(self, call: Call, ticket: str, file: str) -> Answer:
        check(re.fullmatch(r"att\w{14}", file), "an unknown file")
        check(self.tickets.get(ticket) == file, "a download address nobody handed out")
        if file in self.broken:
            return Answer(410, text="expired")
        return Answer(200, content=self.bytes[file])


SIMULATION = Airtable
