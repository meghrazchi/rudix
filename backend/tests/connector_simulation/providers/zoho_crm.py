"""A Zoho CRM organization in the European data center: records, notes, people, and rights."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Readers, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_REF = "https://www.zoho.com/crm/developer/docs/api/v8"
_API = "/crm/v8"
_ACCOUNTS = "https://accounts.zoho.eu/oauth/v2"
_SCOPES = tuple(
    f"ZohoCRM.{name}.READ"
    for name in (
        "modules.deals",
        "modules.accounts",
        "modules.leads",
        "modules.solutions",
        "modules.notes",
        "users",
        "org",
        "settings.data_sharing",
        "settings.fields",
        "settings.profiles",
        "settings.roles",
    )
)
# id -> (name, profile, role). Vera administers, Mia is above the two sellers, Ivan's profile
# may not view deals and leads.
_PEOPLE = {
    "1001": ("vera", "501", "601"),
    "1002": ("olga", "502", "603"),
    "1003": ("paul", "502", "603"),
    "1004": ("mia", "502", "602"),
    "1005": ("ivan", "503", "603"),
}
_ALL_MODULES = ("Deals", "Accounts", "Leads", "Solutions", "Contacts", "Notes")
_PROFILES = {
    "501": _ALL_MODULES,
    "502": _ALL_MODULES,
    "503": ("Accounts", "Solutions", "Contacts", "Notes"),
}
_ROLES = {"601": None, "602": "601", "603": "602"}
_FIELDS = {
    "Deals": (
        "Deal_Name Amount Currency Stage Closing_Date Account_Name Contact_Name Owner "
        "Description Modified_Time Record_Status__s"
    ),
    "Accounts": "Account_Name Industry Website Parent_Account Owner Description Modified_Time",
    "Leads": "Full_Name Company Lead_Status Annual_Revenue Owner Description Modified_Time",
    "Solutions": "Solution_Title Status Question Answer Owner Modified_Time",
}
_KINDS = {"Deals": "deal", "Accounts": "account", "Leads": "lead", "Solutions": "solution"}


def stamp(moment: datetime) -> str:
    """Zoho answers in the time zone of the person who signed in."""
    return moment.isoformat(timespec="seconds")


class ZohoCrm(Service):
    key = "zoho_crm"
    docs = (
        f"{_REF}/get-records.html",
        f"{_REF}/get-deleted-records.html",
        f"{_REF}/get-notes.html",
        f"{_REF}/get-related-records.html",
        f"{_REF}/get-users.html",
        f"{_REF}/get-org-data.html",
        f"{_REF}/get-roles.html",
        f"{_REF}/get-profiles.html",
        f"{_REF}/field-meta.html",
        f"{_REF}/retrieve-data-sharing-settings.html",
        f"{_REF}/api-limits.html",
        f"{_REF}/status-codes.html",
    )
    sign_in = SignIn(
        docs=(
            f"{_REF}/auth-request.html",
            f"{_REF}/access-refresh.html",
            f"{_REF}/revoke-tokens.html",
            "https://www.zoho.com/accounts/protocol/oauth/multi-dc.html",
        ),
        authorize_url=f"{_ACCOUNTS}/auth",
        token_url=f"{_ACCOUNTS}/token",
        scopes=_SCOPES,
        scope_separator=",",
        authorize_extra={"access_type": "offline", "prompt": "consent"},
        expires_in=3600,
        omits_refresh=True,
        errors_with_200=True,
        # The documentation shows the token in the address; Rudix sends it in the body.
        revoke=Revoke("POST", f"{_ACCOUNTS}/token/revoke", "form"),
        answer=lambda: {"api_domain": "https://www.zohoapis.eu"},
        keeps={"api_domain": "https://www.zohoapis.eu"},
    )
    api_hosts = frozenset({"www.zohoapis.eu"})
    connect = {"zoho_domain": "zoho.eu"}
    page_size = 2
    pages = 6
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
    # A used-up day has no time in the answer, so the connector asks again after an hour.
    long_wait = 3600

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.seeded = False
        self.records: dict[str, dict[str, dict[str, Any]]] = {name: {} for name in _FIELDS}
        self.deleted: dict[str, list[dict[str, Any]]] = {name: [] for name in _FIELDS}
        self.converted: set[str] = set()
        self.notes: dict[str, dict[str, Any]] = {}
        self.sharing = {
            "Deals": "private",
            "Accounts": "public_read_only",
            "Leads": "private",
            "Solutions": "public_read_write",
            "Contacts": "private",
        }
        self.profiles = {key: set(found) for key, found in _PROFILES.items()}
        self.inactive: set[str] = set()
        self.hidden_fields: dict[str, set[str]] = {}
        self.refused: set[str] = set()
        self.counter = 5_725_767_000_000_000_100
        self.account = self._account(self.own("Anvil Works"))
        self._account(self.own("Bolt Works"))
        self.first = self._deal(self.own("Big order"), "1002", account=self.account)
        self.second = self._deal(self.own("Small order"), "1002")
        self.third = self._deal(self.own("Old order"), "1001")
        self.lead = self._lead(self.own("Pat Buyer"), "1003")
        self._lead(self.own("Kim Asker"), "1002")
        self._solution(self.own("Reset a password"))
        self._note(self.first, self.own("called on Monday"))
        self._note(self.account, self.own("moved to Berlin"))
        self._note(self.lead, self.own("met at the fair"))
        self.seeded = True

    def _time(self) -> datetime:
        return self.tick() if self.seeded else self.early()

    def _next(self) -> str:
        self.counter += 1
        return str(self.counter)

    def _user(self, number: str) -> dict[str, str]:
        return {"id": number, "name": f"{_PEOPLE[number][0].title()} Person"}

    def readers(self, module: str, owner: str) -> Readers:
        """What Zoho's help pages say, worked out without the connector."""
        above = (
            {"1001"}
            if owner == "1001"
            else {"1001", owner} | ({"1004"} if _PEOPLE[owner][2] == "603" else set())
        )
        people = set(_PEOPLE) if self.sharing[module] != "private" else above
        return frozenset(
            self.person(_PEOPLE[key][0])
            for key in people - self.inactive
            if module in self.profiles[_PEOPLE[key][1]]
        )

    def _record(self, module: str, row: dict[str, Any], *text: str) -> str:
        key, owner = self._next(), row.pop("Owner")
        title = str(next(iter(row.values())))
        self.records[module][key] = {
            **row,
            "id": key,
            "Owner": self._user(owner),
            "Modified_Time": stamp(self._time()),
        }
        item = f"{_KINDS[module]}:{key}"
        self.expected[item] = Expect(
            title,
            self.readers(module, owner),
            (title, f"{_PEOPLE[owner][0].title()} Person", *text),
        )
        return item

    def _account(self, name: str) -> str:
        row = {
            "Account_Name": name,
            "Owner": "1002",
            "Industry": "Tools",
            "Website": "https://anvil.example.test",
            "Parent_Account": None,
        }
        return self._record("Accounts", row, "Tools", "https://anvil.example.test")

    def _deal(self, name: str, owner: str, *, account: str = "") -> str:
        linked = None
        text = ["1234567.89 EUR", "Qualification", "2026-12-01", "about the order"]
        if account:
            _, key, row = self._row(account)
            linked = {"id": key, "name": row["Account_Name"]}
            text.append(row["Account_Name"])
        return self._record(
            "Deals",
            {
                "Deal_Name": name,
                "Owner": owner,
                "Amount": 1234567.89,
                "Stage": "Qualification",
                "Closing_Date": "2026-12-01",
                "Account_Name": linked,
                # Contacts are private here, so the name must not get into the text.
                "Contact_Name": {"id": "1", "name": "Hidden Contact"},
                "Description": "about the order",
                "Record_Status__s": "Available",
            },
            *text,
        )

    def _lead(self, name: str, owner: str) -> str:
        row = {"Full_Name": name, "Owner": owner, "Company": "Fair Ltd", "Lead_Status": "New"}
        return self._record("Leads", row, "Fair Ltd", "New")

    def _solution(self, title: str) -> str:
        row = {
            "Solution_Title": title,
            "Owner": "1002",
            "Question": "How do I reset it?",
            "Answer": "<div>Open <b>Settings</b></div>",
        }
        return self._record("Solutions", row, "How do I reset it?", "Open Settings")

    def _row(self, item: str) -> tuple[str, str, dict[str, Any]]:
        kind, _, key = item.partition(":")
        module = next(name for name, value in _KINDS.items() if value == kind)
        return module, key, self.records[module][key]

    def _note(self, item: str, text: str) -> None:
        module, key, _ = self._row(item)
        number, now = self._next(), stamp(self._time())
        self.notes[number] = {
            "id": number,
            "Note_Title": None,
            "Note_Content": text,
            "Owner": self._user("1002"),
            "Created_By": self._user("1002"),
            "Created_Time": now,
            "Modified_Time": now,
            "Parent_Id": {"id": key, "name": "x", "module": {"api_name": module, "id": "7"}},
        }
        want = self.expected[item]
        self.expected[item] = Expect(want.title, want.readers, (*want.text, text))

    def _touch(self, item: str) -> None:
        self._row(item)[2]["Modified_Time"] = stamp(self._time())

    def _give(self, item: str, owner: str) -> None:
        """Another owner, and with that other readers."""
        module, _, row = self._row(item)
        old = row["Owner"]["name"]
        row["Owner"] = self._user(owner)
        self._touch(item)
        want = self.expected[item]
        text = tuple(row["Owner"]["name"] if part == old else part for part in want.text)
        self.expected[item] = Expect(want.title, self.readers(module, owner), text)

    # -- changes ---------------------------------------------------------------------

    def add_item(self, title: str, text: str) -> str:
        item = self._deal(title, "1003")
        self._note(item, text)
        return item

    def edit(self) -> None:
        """A new amount on a deal, and a new note that changes no record."""
        self._row(self.first)[2]["Amount"] = 900
        self._touch(self.first)
        want = self.expected[self.first]
        text = tuple("900 EUR" if part.startswith("1234567") else part for part in want.text)
        self.expected[self.first] = Expect(want.title, want.readers, text)
        self._note(self.account, self.own("opened a second site"))

    def rename(self) -> None:
        title = self.own("Huge order")
        self._row(self.first)[2]["Deal_Name"] = title
        self._touch(self.first)
        want = self.expected[self.first]
        self.expected[self.first] = Expect(title, want.readers, (title, *want.text[1:]))

    def _remove(self, item: str) -> None:
        module, key, _ = self._row(item)
        del self.records[module][key], self.expected[item]
        self.deleted[module].append(
            {
                "id": key,
                "type": "recycle",
                "display_name": "x",
                "deleted_by": self._user("1001"),
                "deleted_time": stamp(self._time()),
            }
        )

    def delete(self) -> None:
        self._remove(self.third)

    def convert(self) -> None:
        self.converted.add(self._row(self.lead)[1])
        self._touch(self.lead)
        del self.expected[self.lead]

    def access_lost(self) -> None:
        self._give(self.second, "1003")

    def restricts(self) -> str:
        return self.first

    def restrict(self) -> str:
        secret = self.own("secret discount")
        self._note(self.first, secret)
        self._give(self.first, "1001")
        return secret

    def add_sparse(self) -> None:
        key = self._next()
        now = stamp(self._time())
        self.records["Accounts"][key] = {"id": key, "Modified_Time": now}
        self.expected[f"account:{key}"] = Expect(
            f"Account {key}", self.readers("Accounts", "1001"), ("Type: Account",)
        )

    def add_odd(self) -> None:
        orphan = self._deal(self.own("Nobody's"), "1002")
        self._row(orphan)[2]["Owner"] = None
        want = self.expected[orphan]
        self.expected[orphan] = Expect(want.title, UNKNOWN, (want.title,))
        draft = self._deal(self.own("Half written"), "1002")
        self._row(draft)[2]["Record_Status__s"] = "Draft"
        del self.expected[draft]
        locked = self._deal(self.own("Refused"), "1002")
        want = self.expected[locked]
        self._note(locked, "never readable")
        self.refused.add(self._row(locked)[1])
        # Its notes are refused; the record itself is there for its readers.
        self.expected[locked] = want
        # Without an id nothing can be done with a row.
        now = stamp(self._time())
        self.records["Accounts"]["broken"] = {"id": None, "Modified_Time": now}

    # -- answers ---------------------------------------------------------------------

    def is_signed_in(self, call: Call) -> bool:
        return call.headers.get("authorization") == f"Zoho-oauthtoken {self.auth.access}"

    def unauthorized(self) -> Answer:
        return self._error(401, "INVALID_TOKEN")

    def rate_limited(self, seconds: int) -> Answer:
        if seconds < 60:
            return self._error(429, "TOO_MANY_REQUESTS")
        answer = self._error(429, "TOO_MANY_REQUESTS")
        answer.headers["X-API-CREDITS-REMAINING"] = "0"
        return answer

    def _error(self, status: int, code: str) -> Answer:
        body = {"code": code, "details": {}, "message": "simulated", "status": "error"}
        return Answer(status, json=body)

    def _rows(self, name: str, rows: list[Any], **info: Any) -> Answer:
        if not rows and not info.get("more_records"):
            return Answer(204)
        return Answer(200, json={name: rows, "info": {"count": len(rows), **info}})

    def _since(self, call: Call) -> datetime | None:
        value = call.headers.get("if-modified-since")
        if value is None:
            return None
        moment = datetime.fromisoformat(value)
        check(moment.tzinfo is not None and "T" in value, "ISO 8601 with an offset")
        return moment

    def _paged(self, call: Call, listing: str, rows: list[Any], *, main: bool = False) -> Answer:
        limit = int(call.query.get("per_page", 200))
        check(1 <= limit <= 200, "per_page is at most 200")
        check(not {"page", "page_token"} <= set(call.query), "page or page_token, not both")
        # A token only fits the request it was handed out for.
        bound = {k: v for k, v in call.query.items() if k not in ("page_token", "page")}
        bound["since"] = call.headers.get("if-modified-since", "")
        name = f"{listing}:{sorted(bound.items())}"
        token = call.query.get("page_token")
        if page := call.query.get("page"):
            start = (int(page) - 1) * limit
            part, more = self.paging.numbered(name, rows, limit=limit, start=start)
            return self._rows("data", part, more_records=more, next_page_token=None)
        part, token = self.paging.cut(name, rows, limit=limit, token=token, main=main)
        return self._rows("data", part, more_records=token is not None, next_page_token=token)

    def _shown(self, call: Call, row: dict[str, Any]) -> dict[str, Any]:
        """Only the fields that were asked for."""
        names = call.query["fields"].split(",")
        check(len(names) <= 50 and len(names) == len(set(names)), "at most 50 different fields")
        shown = {name: row.get(name) for name in names if name in row or name != "Currency"}
        if "Currency" in names:
            shown["Currency"] = "EUR"
        return {"id": row["id"], **shown}

    def _module(self, call: Call, module: str) -> Answer:
        rows = list(self.records[module].values())
        converted = call.query.get("converted", "false") == "true"
        rows = [row for row in rows if (row["id"] in self.converted) is converted]
        for name in call.query["fields"].split(","):
            check(name in _FIELDS[module].split(), f"{module} has no field {name}")
        if ids := call.query.get("ids"):
            check(len(ids.split(",")) <= 100, "too many ids")
            check(set(call.query) == {"ids", "fields"}, "ids go alone")
            found = [self._shown(call, row) for row in rows if row["id"] in ids.split(",")]
            return self._rows("data", found, more_records=False)
        if set(call.query) == {"fields", "per_page"} and call.query["per_page"] == "1":
            # Sorting is optional: this only asks whether the module can be read.
            shown = [self._shown(call, row) for row in rows[:1]]
            return self._rows("data", shown, more_records=len(rows) > 1)
        check(call.query.get("sort_by") == "Modified_Time", "sorted by the last change")
        check(call.query.get("sort_order") == "asc", "ascending")
        rows.sort(key=lambda row: (datetime.fromisoformat(row["Modified_Time"]), str(row["id"])))
        if since := self._since(call):
            rows = [r for r in rows if datetime.fromisoformat(r["Modified_Time"]) >= since]
        shown = [self._shown(call, row) for row in rows]
        return self._paged(call, module, shown, main=module == "Deals" and not converted)

    _LIST = ("ids", "sort_by", "sort_order", "per_page", "page_token", "converted")

    @route("GET", f"{_API}/Deals", query=("fields",), optional=_LIST)
    def _route_deals(self, call: Call) -> Answer:
        return self._module(call, "Deals")

    @route("GET", f"{_API}/Accounts", query=("fields",), optional=_LIST)
    def _accounts(self, call: Call) -> Answer:
        return self._module(call, "Accounts")

    @route("GET", f"{_API}/Leads", query=("fields",), optional=_LIST)
    def _leads(self, call: Call) -> Answer:
        return self._module(call, "Leads")

    @route("GET", f"{_API}/Solutions", query=("fields",), optional=_LIST)
    def _solutions(self, call: Call) -> Answer:
        return self._module(call, "Solutions")

    @route("GET", f"{_API}/Notes", query=("fields",), optional=("per_page", "page", "page_token"))
    def _all_notes(self, call: Call) -> Answer:
        since = self._since(call)
        rows = [
            self._shown(call, note)
            for note in self.notes.values()
            if since is None or datetime.fromisoformat(note["Modified_Time"]) >= since
        ]
        return self._paged(call, "Notes", rows)

    @route(
        "GET",
        f"{_API}/{{module}}/{{key}}/Notes",
        query=("fields",),
        optional=("page", "per_page", "page_token"),
    )
    def _record_notes(self, call: Call, module: str, key: str) -> Answer:
        if key not in self.records.get(module, {}):
            return self._error(400, "INVALID_DATA")
        if key in self.refused:
            return self._error(403, "NO_PERMISSION")
        rows = [
            self._shown(call, note)
            for note in self.notes.values()
            if (note["Parent_Id"] or {}).get("id") == key
        ]
        return self._paged(call, f"notes of {key}", rows)

    @route("GET", f"{_API}/{{module}}/deleted", optional=("type", "page", "per_page"))
    def _deleted_records(self, call: Call, module: str) -> Answer:
        check(module in _FIELDS, "an unknown module")
        check(call.query.get("type", "all") in ("all", "recycle", "permanent"), "unknown type")
        since = self._since(call)
        rows = [
            row
            for row in self.deleted[module]
            if since is None or datetime.fromisoformat(row["deleted_time"]) >= since
        ]
        return self._paged(call, f"deleted {module}", rows)

    @route("GET", f"{_API}/users", query=("type",), optional=("page", "per_page"))
    def _users(self, call: Call) -> Answer:
        kind = call.query["type"]
        check(
            kind in ("CurrentUser", "ActiveConfirmedUsers", "ActiveConfirmedAdmins"),
            "an unknown kind of users",
        )
        keys = ["1001"] if kind != "ActiveConfirmedUsers" else list(_PEOPLE)
        rows = [
            {
                **self._user(key),
                "full_name": self._user(key)["name"],
                "email": self.person(_PEOPLE[key][0]),
                "status": "active",
                "confirm": True,
                "profile": {"id": _PEOPLE[key][1], "name": "Profile"},
                "role": {"id": _PEOPLE[key][2], "name": "Role"},
            }
            for key in keys
            if key not in self.inactive
        ]
        return self._rows("users", rows, page=1, per_page=200, more_records=False)

    @route("GET", f"{_API}/org")
    def _org(self, call: Call) -> Answer:
        org = {
            "id": "9",
            "zgid": "808232144",
            "domain_name": "org808232144",
            "iso_code": "EUR",
            "hierarchy_preferences": {"type": "Role_Hierarchy"},
        }
        return Answer(200, json={"org": [org]})

    @route("GET", f"{_API}/settings/roles")
    def _roles(self, call: Call) -> Answer:
        rows = [
            {"id": key, "name": "Role", "reporting_to": {"id": boss, "name": "x"} if boss else None}
            for key, boss in _ROLES.items()
        ]
        return Answer(200, json={"roles": rows})

    @route("GET", f"{_API}/settings/profiles/{{key}}")
    def _profile(self, call: Call, key: str) -> Answer:
        entries = [
            {
                "display_label": word,
                "module": module,
                "id": "3",
                "name": f"Crm_Implied_{word}_{module}",
                "enabled": module in self.profiles[key],
            }
            for module in _ALL_MODULES
            for word in ("View", "Edit")
        ]
        profile = {"id": key, "type": "normal_profile", "permissions_details": entries}
        return Answer(200, json={"profiles": [profile]})

    @route("GET", f"{_API}/settings/data_sharing")
    def _data_sharing(self, call: Call) -> Answer:
        rows = [
            {
                "share_type": value,
                "public_in_portals": False,
                "rule_computation_running": False,
                "module": {"api_name": module, "id": "7"},
            }
            for module, value in self.sharing.items()
        ]
        return Answer(200, json={"data_sharing": rows})

    @route("GET", f"{_API}/settings/fields", query=("module",))
    def _fields(self, call: Call) -> Answer:
        module = call.query["module"]
        check(module in _FIELDS, "an unknown module")
        rows = [
            {
                "api_name": name,
                "visible": True,
                "profiles": [
                    {"id": key, "name": "Profile", "permission_type": "read_write"}
                    for key in self.profiles
                    if key not in self.hidden_fields.get(name, set())
                ],
            }
            for name in _FIELDS[module].split()
        ]
        return Answer(200, json={"fields": rows})


SIMULATION = ZohoCrm
