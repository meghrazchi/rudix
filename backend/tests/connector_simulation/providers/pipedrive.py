"""A Pipedrive company with deals, organizations, leads, notes, and files."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import (
    UNKNOWN,
    Arrives,
    Expect,
    Readers,
    Service,
    iso,
)
from tests.connector_simulation.wire import Answer, Call, check, route

_REF = "https://developers.pipedrive.com/docs/api/v1"
_GUIDE = "https://pipedrive.readme.io/docs"
_COUNTS = "notes_count,files_count"
_SCOPE = "base,deals:read,contacts:read,leads:read,users:read"
_PEOPLE = {1: "vera", 2: "olga", 3: "paul"}
_EVERYONE = frozenset(_PEOPLE)


class Pipedrive(Service):
    key = "pipedrive"
    docs = (
        f"{_REF}/openapi.yaml",
        f"{_REF}/openapi-v2.yaml",
        f"{_GUIDE}/core-api-concepts-rate-limiting",
        f"{_GUIDE}/core-api-concepts-pagination",
    )
    page_size = 2
    pages = 8
    main_route = "route_deals"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {"move": "records are in no folder"}
    narrows = True

    def __init__(self, name: str) -> None:
        # Every company has a host of its own.
        self.site = f"https://{name}.pipedrive.com"
        self.api_hosts = frozenset({f"{name}.pipedrive.com"})
        self.sign_in = SignIn(
            docs=(f"{_GUIDE}/marketplace-oauth-authorization", f"{_GUIDE}/app-uninstallation"),
            authorize_url="https://oauth.pipedrive.com/oauth/authorize",
            token_url="https://oauth.pipedrive.com/oauth/token",
            # The sign-in address takes no scopes; they are set on the app.
            scopes=(),
            client_auth="basic",
            expires_in=3600,
            revoke=Revoke(
                "POST",
                "https://oauth.pipedrive.com/oauth/revoke",
                "basic_form",
                # The real service takes both; the simulated form style takes access tokens.
                gives_back=("access",),
            ),
            answer=lambda: {"scope": _SCOPE, "api_domain": self.site},
            keeps={"api_domain": self.site},
        )
        super().__init__(name)

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.seeded = False
        self.records: dict[str, dict[str, dict[str, Any]]] = {
            "deals": {},
            "organizations": {},
            "leads": {},
            "persons": {},
        }
        self.permitted: dict[tuple[str, str], set[int]] = {}
        self.notes: dict[int, dict[str, Any]] = {}
        self.files: dict[int, dict[str, Any]] = {}
        self.blobs: dict[int, bytes] = {}
        self.counter = 100
        self.org = self._org(self.own("Anvil Works"), _EVERYONE)
        self.other_org = self._org(self.own("Bolt Works"), {1, 2})
        self.person = self._person(self.own("Pat Buyer"), _EVERYONE)
        self.first = self._deal(self.own("Big order"), _EVERYONE, org=self.org, person=self.person)
        self.second = self._deal(self.own("Small order"), {1, 2}, org=self.org)
        self.third = self._deal(self.own("Old order"), {1})
        self.archived = self._deal(self.own("Shelved order"), _EVERYONE, archived=True)
        self.lead = self._lead(self.own("Maybe order"), {1, 3})
        self._lead(self.own("Other lead"), _EVERYONE)
        self._note(self.first, self.own("called on Monday"))
        self._note(self.org, self.own("moved to Berlin"))
        self._note(self.lead, self.own("met at the fair"))
        self.paper = self._file(self.first, self.own("offer") + ".pdf", b"%PDF offer")
        self._file(self.second, self.own("terms") + ".txt", self.own("net 30").encode())
        self.seeded = True

    def _time(self) -> datetime:
        return self.tick() if self.seeded else self.early()

    def _next(self) -> int:
        self.counter += 1
        return self.counter

    def _record(self, kind: str, key: str, row: dict[str, Any], permitted: set[int]) -> None:
        self.records[kind][key] = {**row, "update_time": iso(self._time())}
        self.permitted[(kind, key)] = set(permitted)

    def _readers(self, permitted: set[int] | frozenset[int]) -> Readers:
        return frozenset(self.person_of(user) for user in permitted)

    def person_of(self, user: int) -> str:
        return Service.person(self, _PEOPLE[user])

    def _org(self, name: str, permitted: set[int] | frozenset[int]) -> str:
        key = str(self._next())
        row = {"id": int(key), "name": name, "owner_id": 2, "address": {"value": "1 Main St"}}
        self._record("organizations", key, row, set(permitted))
        item = f"organization:{key}"
        self.expected[item] = Expect(name, self._readers(set(permitted)), ("1 Main St",))
        return item

    def _person(self, name: str, permitted: set[int] | frozenset[int]) -> int:
        key = self._next()
        self._record("persons", str(key), {"id": key, "name": name}, set(permitted))
        return key

    def _deal(
        self,
        title: str,
        permitted: set[int] | frozenset[int],
        *,
        org: str = "",
        person: int | None = None,
        archived: bool = False,
    ) -> str:
        key = str(self._next())
        row = {
            "id": int(key),
            "title": title,
            "owner_id": 2,
            "org_id": int(org.partition(":")[2]) if org else None,
            "person_id": person,
            "pipeline_id": 1,
            "stage_id": 1,
            "value": 500,
            "currency": "EUR",
            "status": "open",
            "is_deleted": False,
            "is_archived": archived,
            "visible_to": 3,
        }
        self._record("deals", key, row, set(permitted))
        item = f"deal:{key}"
        text = [title, "500 EUR", "Sales", "Qualified", "Olga Owner"]
        if org:
            text.append(self.records["organizations"][org.partition(":")[2]]["name"])
        if person:
            text.append(self.records["persons"][str(person)]["name"])
        self.expected[item] = Expect(title, self._readers(set(permitted)), tuple(text))
        return item

    def _lead(self, title: str, permitted: set[int] | frozenset[int]) -> str:
        key = f"00000000-0000-4000-8000-{self._next():012d}"
        row = {
            "id": key,
            "title": title,
            "owner_id": 1,
            "organization_id": None,
            "person_id": None,
            "is_archived": False,
            "deal_id": None,
            "value": {"amount": 20, "currency": "EUR"},
            "visible_to": "3",
        }
        self._record("leads", key, row, set(permitted))
        item = f"lead:{key}"
        self.expected[item] = Expect(title, self._readers(set(permitted)), ("20 EUR",))
        return item

    def _row(self, item: str) -> tuple[str, str, dict[str, Any]]:
        kind, _, key = item.partition(":")
        return f"{kind}s", key, self.records[f"{kind}s"][key]

    def _note(self, item: str, text: str) -> None:
        kind, key, row = self._row(item)
        number, now = self._next(), iso(self._time())
        field = {"deals": "deal_id", "organizations": "org_id", "leads": "lead_id"}[kind]
        note = {
            "id": number,
            "content": f"<p>{text}</p>",
            "user_id": 1,
            "add_time": now,
            "update_time": now,
            "active_flag": True,
            "deal_id": None,
            "org_id": None,
            "lead_id": None,
            "person_id": None,
            field: key if kind == "leads" else int(key),
        }
        # A note on a deal also carries the organization of the deal.
        if kind == "deals":
            note["org_id"] = row["org_id"]
        self.notes[number] = note
        want = self.expected[item]
        self.expected[item] = Expect(want.title, want.readers, (*want.text, text))

    def _file(self, parent: str, name: str, content: bytes, **extra: Any) -> str:
        kind, key, row = self._row(parent)
        number, now = self._next(), self._time().strftime("%Y-%m-%d %H:%M:%S")
        links = {"deal_id": None, "org_id": None, "lead_id": None, "person_id": None}
        links[{"deals": "deal_id", "organizations": "org_id", "leads": "lead_id"}[kind]] = (
            key if kind == "leads" else int(key)
        )
        if kind == "deals":
            links["org_id"] = row["org_id"]
        self.files[number] = {
            "id": number,
            **links,
            "file_name": name,
            "name": name,
            "file_size": len(content),
            "add_time": now,
            "update_time": now,
            "active_flag": True,
            "inline_flag": False,
            "mail_message_id": None,
            "activity_id": None,
            "remote_location": "s3",
            **extra,
        }
        self.blobs[number] = content
        item = f"file:{number}"
        permitted = set(self.permitted[(kind, key)])
        if links["org_id"] is not None:
            permitted &= self.permitted[("organizations", str(links["org_id"]))]
        self.expected[item] = Expect(name, self._readers(permitted), content=content)
        return item

    def _touch(self, item: str) -> None:
        self._row(item)[2]["update_time"] = iso(self._time())

    def _expect(self, item: str, **changes: Any) -> None:
        want = self.expected[item]
        values = {"title": want.title, "readers": want.readers, "text": want.text, **changes}
        self.expected[item] = Expect(**values)

    # -- changes ---------------------------------------------------------------------

    def add_item(self, title: str, text: str) -> str:
        item = self._deal(title, _EVERYONE)
        self._note(item, text)
        return item

    def edit(self) -> None:
        """A new value on a deal, and a new note that changes no record."""
        self._row(self.first)[2]["value"] = 900
        self._touch(self.first)
        want = self.expected[self.first]
        self._expect(self.first, text=tuple(t.replace("500 EUR", "900 EUR") for t in want.text))
        self._note(self.org, self.own("opened a second site"))

    def rename(self) -> None:
        title = self.own("Huge order")
        self._row(self.first)[2]["title"] = title
        self._touch(self.first)
        old = self.expected[self.first]
        self._expect(self.first, title=title, text=(title, *old.text[1:]))

    def delete(self) -> None:
        row = self._row(self.third)[2]
        row.update(is_deleted=True, status="deleted")
        self._touch(self.third)
        del self.expected[self.third]

    def access_lost(self) -> None:
        kind, key, _ = self._row(self.second)
        self.permitted[(kind, key)] = {1}
        self._touch(self.second)
        closed = frozenset({self.person_of(1)})
        self._expect(self.second, readers=closed)
        for item in list(self.expected):
            number = item.partition(":")[2]
            if item.startswith("file:") and str(self.files[int(number)]["deal_id"]) == key:
                want = self.expected[item]
                self.expected[item] = Expect(want.title, closed, content=want.content)

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("secret discount")
        self._note(self.first, secret)
        kind, key, _ = self._row(self.first)
        self.permitted[(kind, key)] = {1}
        self._touch(self.first)
        closed = frozenset({self.person_of(1)})
        # The contact and the organization are still seen by the only reader left.
        self._expect(self.first, readers=closed)
        paper = self.expected[self.paper]
        self.expected[self.paper] = Expect(paper.title, closed, content=paper.content)
        return secret

    def add_sparse(self) -> None:
        key = str(self._next())
        self._record("deals", key, {"id": int(key)}, set(_EVERYONE))
        self.expected[f"deal:{key}"] = Expect(
            f"Deal {key}", self._readers(_EVERYONE), ("Type: Deal",)
        )

    def add_odd(self) -> None:
        hidden = self._deal(self.own("Untold"), _EVERYONE)
        del self.permitted[("deals", hidden.partition(":")[2])]
        self._expect(hidden, readers=UNKNOWN)
        for name, extra in (
            ("huge.pdf", {"file_size": 26 * 1024 * 1024}),
            ("movie.mp4", {}),
            ("mail.pdf", {"mail_message_id": "m1"}),
            ("drive.pdf", {"remote_location": "googledrive"}),
        ):
            del self.expected[self._file(self.first, name, b"skipped", **extra)]
        gone = self._file(self.first, "lost.pdf", b"lost")
        del self.blobs[int(gone.partition(":")[2])]
        self.expected[gone] = Expect("lost.pdf", self._readers(_EVERYONE))

    # -- answers ---------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(seconds)}
        return Answer(429, headers=headers, json={"success": False, "error": "Rate limit"})

    def _ok(self, data: Any, **extra: Any) -> Answer:
        body = {"success": True, "data": data}
        if extra:
            body["additional_data"] = extra
        return Answer(200, json=body)

    def _missing(self) -> Answer:
        return Answer(404, json={"success": False, "error": "Not found"})

    def _offset(self, call: Call, listing: str, rows: list[Any]) -> Answer:
        start, limit = int(call.query.get("start", 0)), int(call.query.get("limit", 100))
        check(limit <= 500, "the limit is too high")
        part, more = self.paging.numbered(listing, rows, limit=limit, start=start)
        paging = {"start": start, "limit": limit, "more_items_in_collection": more}
        if more:
            paging["next_start"] = start + len(part)
        return self._ok(part, pagination=paging)

    def _cursor(self, call: Call, listing: str, rows: list[Any]) -> Answer:
        limit = int(call.query["limit"])
        check(1 <= limit <= 500, "the limit is out of range")
        check(call.query["sort_by"] == "id", "sorted by id")
        check(call.query["sort_direction"] == "asc", "ascending")
        check(call.query["include_fields"] == _COUNTS, "only documented extra fields")
        rows = sorted(rows, key=lambda row: row["id"])
        if since := call.query.get("updated_since"):
            check(len(since) == 20 and since.endswith("Z"), "RFC3339 without fractions")
            rows = [row for row in rows if row["update_time"] >= since]
        part, token = self.paging.cut(
            listing,
            [self._counted(row) for row in rows],
            limit=limit,
            token=call.query.get("cursor"),
            main=listing == "deals",
        )
        return self._ok(part, next_cursor=token)

    def _counted(self, row: dict[str, Any]) -> dict[str, Any]:
        def on(entry: dict[str, Any]) -> bool:
            field = "deal_id" if "title" in row or "value" in row else "org_id"
            return entry.get(field) == row["id"]

        return {
            **row,
            "notes_count": sum(map(on, self.notes.values())),
            "files_count": sum(map(on, self.files.values())),
        }

    def _deals(self, call: Call, archived: bool) -> list[dict[str, Any]]:
        deleted = call.query.get("status") == "deleted"
        check(call.query.get("status") in (None, "deleted"), "an unknown status")
        return [
            row
            for row in self.records["deals"].values()
            if row.get("is_archived", False) is archived and row.get("is_deleted", False) is deleted
        ]

    _LIST = ("limit", "sort_by", "sort_direction", "include_fields")

    @route("GET", "/api/v2/deals", query=_LIST, optional=("cursor", "updated_since", "status"))
    def _route_deals(self, call: Call) -> Answer:
        return self._cursor(call, "deals", self._deals(call, False))

    @route(
        "GET", "/api/v2/deals/archived", query=_LIST, optional=("cursor", "updated_since", "status")
    )
    def _deals_archived(self, call: Call) -> Answer:
        return self._cursor(call, "deals_archived", self._deals(call, True))

    @route("GET", "/api/v2/organizations", query=_LIST, optional=("cursor", "updated_since"))
    def _organizations(self, call: Call) -> Answer:
        rows = list(self.records["organizations"].values())
        return self._cursor(call, "organizations", rows)

    def _one(self, call: Call, kind: str, key: str) -> Answer:
        if kind in ("deals", "organizations") and "include_fields" in call.query:
            check(call.query["include_fields"] == _COUNTS, "only documented extra fields")
        row = self.records[kind].get(key)
        if row is None:
            return self._missing()
        return self._ok(self._counted(row) if kind in ("deals", "organizations") else row)

    @route("GET", "/api/v2/deals/{key}", optional=("include_fields",))
    def _deal_by_id(self, call: Call, key: str) -> Answer:
        return self._one(call, "deals", key)

    @route("GET", "/api/v2/organizations/{key}", optional=("include_fields",))
    def _organization_by_id(self, call: Call, key: str) -> Answer:
        return self._one(call, "organizations", key)

    @route("GET", "/api/v2/persons/{key}")
    def _person_by_id(self, call: Call, key: str) -> Answer:
        return self._one(call, "persons", key)

    @route("GET", "/api/v2/pipelines", query=("limit",), optional=("cursor",))
    def _pipelines(self, call: Call) -> Answer:
        return self._ok([{"id": 1, "name": "Sales"}], next_cursor=None)

    @route("GET", "/api/v2/stages", query=("limit",), optional=("cursor",))
    def _stages(self, call: Call) -> Answer:
        return self._ok([{"id": 1, "name": "Qualified"}], next_cursor=None)

    def _leads(self, archived: bool) -> list[dict[str, Any]]:
        return [
            row
            for row in self.records["leads"].values()
            if row["is_archived"] is archived and row["deal_id"] is None
        ]

    @route("GET", "/api/v1/leads", query=("limit", "start"), optional=("updated_since",))
    def _lead_list(self, call: Call) -> Answer:
        since = call.query.get("updated_since", "")
        rows = [row for row in self._leads(False) if row["update_time"] >= since]
        return self._offset(call, "leads", rows)

    @route("GET", "/api/v1/leads/archived", query=("limit", "start"))
    def _lead_archive(self, call: Call) -> Answer:
        return self._offset(call, "leads_archived", self._leads(True))

    @route("GET", "/api/v1/leads/{key}")
    def _lead_by_id(self, call: Call, key: str) -> Answer:
        return self._one(call, "leads", key)

    @route(
        "GET",
        "/api/v1/notes",
        query=("limit", "start", "sort"),
        optional=("deal_id", "org_id", "lead_id", "updated_since"),
    )
    def _note_list(self, call: Call) -> Answer:
        check(call.query["sort"] in ("add_time ASC", "id ASC"), "an unknown sort")
        rows = [note for note in self.notes.values() if note["active_flag"]]
        for name in ("deal_id", "org_id", "lead_id"):
            if value := call.query.get(name):
                rows = [note for note in rows if str(note[name]) == value]
        since = call.query.get("updated_since", "")
        return self._offset(call, "notes", [n for n in rows if n["update_time"] >= since])

    @route("GET", "/api/v1/files", query=("limit", "start", "sort"))
    def _file_list(self, call: Call) -> Answer:
        check(int(call.query["limit"]) <= 100, "at most 100 files")
        order = call.query["sort"]
        check(order in ("id ASC", "update_time DESC"), "an unknown sort")
        newest = order == "update_time DESC"
        rows = sorted(
            self.files.values(),
            key=lambda row: (row["update_time"], row["id"]) if newest else (row["id"], 0),
            reverse=newest,
        )
        return self._offset(call, "files", rows)

    @route("GET", "/api/v1/{kind}/{key}/files", query=("limit", "start"))
    def _record_files(self, call: Call, kind: str, key: str) -> Answer:
        field = {"deals": "deal_id", "organizations": "org_id"}.get(kind)
        check(field, "only deals and organizations are asked for files")
        rows = [row for row in self.files.values() if str(row[str(field)]) == key]
        return self._offset(call, f"files of {kind} {key}", rows)

    @route("GET", "/api/v1/files/{key}")
    def _file_by_id(self, call: Call, key: str) -> Answer:
        row = self.files.get(int(key))
        return self._ok(row) if row else self._missing()

    @route("GET", "/api/v1/files/{key}/download")
    def _download(self, call: Call, key: str) -> Answer:
        content = self.blobs.get(int(key))
        if content is None:
            return self._missing()
        return Answer(200, content=content, headers={"content-type": "application/octet-stream"})

    @route("GET", "/api/v1/{kind}/{key}/permittedUsers")
    def _permitted(self, call: Call, kind: str, key: str) -> Answer:
        check(kind in self.records, "not a record with permitted users")
        found = self.permitted.get((kind, key))
        return self._missing() if found is None else self._ok(sorted(found))

    def _user(self, number: int) -> dict[str, Any]:
        admin = number == 1
        return {
            "id": number,
            "name": "Olga Owner" if number == 2 else f"{_PEOPLE[number].title()} Person",
            "email": self.person_of(number),
            "activated": True,
            "active_flag": True,
            "is_you": admin,
            "role_id": 1,
            "access": [{"app": "global", "admin": admin, "permission_set_id": f"set-{admin}"}],
        }

    @route("GET", "/api/v1/users")
    def _users(self, call: Call) -> Answer:
        return self._ok([self._user(number) for number in _PEOPLE])

    @route("GET", "/api/v1/users/me")
    def _me(self, call: Call) -> Answer:
        return self._ok({**self._user(1), "company_id": 7})


SIMULATION = Pipedrive
