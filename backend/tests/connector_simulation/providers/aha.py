"""An Aha! account: two workspaces with strategy, records, and documents.

Written from the API pages and the OpenAPI description of Aha!.
"""

from __future__ import annotations

import math
import time
from typing import Any

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_API = "https://www.aha.io/api"
_PAGING = ("page", "per_page")
_KINDS = ("releases", "initiatives", "goals", "epics", "features", "pages", "ideas")
# Numbers of workspaces; the last one is not chosen.
_HOME, _LAB, _HIDDEN = "7001", "7002", "7009"
_MEMBERS = {_HOME: ("vera", "olga"), _LAB: ("gino",), _HIDDEN: ("olga",)}
_ROLES = {"vera": 20, "olga": 30, "gino": 50, "dora": 30}


class Aha(Service):
    key = "aha"
    docs = (
        _API,
        "https://secure.aha.io/openapi.json",
        f"{_API}/oauth2",
    )
    pages = 6
    main_route = "listing"
    arrives = {  # noqa: RUF012
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {  # noqa: RUF012
        "refresh": "Aha! documents no refresh token and no expiry of the access token.",
    }

    def __init__(self, name: str) -> None:
        site = f"https://{name}.aha.io"
        self.connect = {"subdomain": name}
        self.settings = {"workspaces": [_HOME, _LAB]}
        self.api_hosts = frozenset({f"{name}.aha.io"})
        self.sign_in = SignIn(
            docs=(f"{_API}/oauth2",),
            authorize_url=f"{site}/oauth/authorize",
            token_url=f"{site}/oauth/token",
            scopes=(),
            refresh_extra=None,
            expires_in=None,
            revoke=None,
        )
        super().__init__(name)

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.number = 100
        self.first = self._record("feature", self.own("Dark mode"), self.own("Switch colours"))
        self._comment(self.first, self.own("Please also at night"))
        self.second = self._record("feature", self.own("Export"), self.own("As a table"))
        self._requirement(self.second, self.own("Commas"), self.own("Quote every cell"))
        self._record("feature", self.own("Search"), self.own("Find anything"))
        self._record("epic", self.own("Payments"), self.own("Cards first"))
        self._record("release", self.own("Spring"), self.own("Theme of spring"))
        self._record("initiative", self.own("Grow"), self.own("More customers"), ws=_LAB)
        self._record("goal", self.own("Retention"), self.own("Keep them"), ws=_LAB)
        self.page_id = self._record("page", self.own("Handbook"), self.own("How we work"))
        self._record("feature", "Elsewhere", "not chosen", ws=_HIDDEN)

    def _readers(self, kind: str, ws: str) -> frozenset[str] | str:
        if kind == "page":
            return UNKNOWN
        return frozenset(self.person(name) for name in _MEMBERS[ws])

    def _record(self, kind: str, title: str, text: str, *, ws: str = _HOME) -> str:
        self.number += 1
        number = str(self.number)
        stamp = millis(self.tick() if hasattr(self, "page_id") else self.early())
        key = f"{kind}:{number}"
        record: dict[str, Any] = {
            "id": number,
            "name": title,
            "reference_num": f"PRJ-{number}",
            "product_id": ws,
            "created_at": stamp,
            "updated_at": stamp,
            "url": f"https://{self.name}.aha.io/{kind}s/PRJ-{number}",
            "comments_count": 0,
        }
        rich = {"body": f"<p>{text}</p>"}
        record["theme" if kind == "release" else "description"] = rich
        self.records[key] = record
        self.comments[number] = []
        if ws != _HIDDEN:
            self.expected[key] = Expect(title, self._readers(kind, ws), (text,))
        return key

    def _comment(self, key: str, text: str) -> None:
        record = self.records[key]
        self.comments[record["id"]].append(
            {
                "id": f"9{record['id']}",
                "body": f"<p>{text}</p>",
                "created_at": record["created_at"],
                "user": {"id": "1", "name": "Carl Commenter"},
            }
        )
        record["comments_count"] += 1
        self._also(key, text, "Carl Commenter")

    def _requirement(self, key: str, title: str, text: str) -> None:
        record = self.records[key]
        self.number += 1
        record["requirements"] = [
            {
                "id": str(self.number),
                "name": title,
                "reference_num": f"PRJ-{record['id']}-1",
                "description": {"body": f"<p>{text}</p>"},
                "comments_count": 1,
            }
        ]
        self.comments[str(self.number)] = [
            {"id": "1", "body": "<p>Agreed</p>", "created_at": record["created_at"]}
        ]
        self._also(key, title, text, "Agreed")

    def _also(self, key: str, *parts: str) -> None:
        if key in self.expected:
            have = self.expected[key]
            self.expected[key] = Expect(have.title, have.readers, (*have.text, *parts))

    def add_item(self, title: str, text: str) -> str:
        return self._record("feature", title, text)

    # -- changes ----------------------------------------------------------------------

    def edit(self) -> None:
        # A comment changes no time of its record.
        self._comment(self.first, self.own("One more wish"))

    def rename(self) -> None:
        title = self.own("Night mode")
        self.records[self.first]["name"] = title
        have = self.expected[self.first]
        self.expected[self.first] = Expect(title, have.readers, have.text)

    def move(self) -> None:
        self.records[self.first]["product_id"] = _LAB
        have = self.expected[self.first]
        self.expected[self.first] = Expect(have.title, self._readers("feature", _LAB), have.text)

    def delete(self) -> None:
        del self.records[self.first]
        del self.expected[self.first]

    def access_lost(self) -> None:
        # Moved into a workspace that is not synced.
        self.records[self.first]["product_id"] = _HIDDEN
        del self.expected[self.first]

    def add_sparse(self) -> None:
        self.records["feature:900"] = {"id": "900", "product_id": _HOME}
        self.comments["900"] = []
        self.expected["feature:900"] = Expect(
            "Feature 900", self._readers("feature", _HOME), ("Feature 900",)
        )

    def add_odd(self) -> None:
        # Listed, but Aha! refuses to show the record itself.
        self.records["feature:901"] = {"id": "901", "product_id": _HOME, "refused": True}
        self.records["feature:902"] = {"id": "902", "product_id": _HOME, "vanished": True}
        key = self.add_item(self.own("Odd comments"), self.own("still here"))
        self.records[key]["comments_count"] = 1
        self.comments[self.records[key]["id"]] = None  # type: ignore[assignment]

    # -- routes -------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        reset = math.floor(time.time()) + seconds
        return Answer(429, headers={"X-Ratelimit-Reset": str(reset)}, json={"error": "limit"})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(bool(call.headers.get("user-agent")), "Aha! asks for a User-Agent")
        check(int(call.query.get("per_page", "1")) <= 200, "per_page is at most 200")

    def _listed(self, call: Call, name: str, rows: list[Any], *, main: bool = False) -> Answer:
        page, size = int(call.query["page"]), int(call.query["per_page"])
        listing = f"{call.path}:{size}"
        # Pages by number: an empty first page, or the last row of a page again on the next.
        quirk = self.paging.quirk if main else ""
        if quirk == "empty_page":
            self.paging.quirk_used = True
            rows = [None] * size + rows
        elif quirk == "repeated_item" and len(rows) > size:
            self.paging.quirk_used = True
            rows = rows[:size] + rows[size - 1 :]
        elif quirk == "endless":
            # Pages by number go on past the end: every start must be a full page on.
            rows = rows + [None] * (-len(rows) % size)
        cut, more = self.paging.numbered(
            listing, rows, limit=size, start=(page - 1) * size, main=main
        )
        total = page + 1 if more else page
        return Answer(
            200,
            json={
                name: [row for row in cut if row is not None],
                "pagination": {
                    "total_records": sum(row is not None for row in rows),
                    "total_pages": total,
                    "current_page": page,
                },
            },
        )

    @route("GET", "/api/v1/products", query=_PAGING)
    def _products(self, call: Call) -> Answer:
        rows = [
            {
                "id": ws,
                "name": f"Workspace {ws}",
                "url": f"https://{self.name}.aha.io/products/{ws}",
            }
            for ws in (_HOME, _LAB, _HIDDEN)
        ]
        return self._listed(call, "products", rows)

    @route("GET", "/api/v1/products/{ws}/users", query=_PAGING)
    def _members(self, call: Call, ws: str) -> Answer:
        rows = [
            {
                "role": _ROLES[name],
                "role_description": "role",
                "user": {"id": str(_ids(name)), "name": name, "email": self.person(name)},
            }
            # dora is disabled and counts as nobody.
            for name in (*_MEMBERS[ws], "dora")
        ]
        return self._listed(call, "project_users", rows)

    @route("GET", "/api/v1/users", query=_PAGING)
    def _users(self, call: Call) -> Answer:
        rows = [{"id": str(_ids(name)), "enabled": name != "dora"} for name in _ROLES]
        return self._listed(call, "users", rows)

    @route("GET", "/api/v1/products/{ws}/{kinds}", query=_PAGING)
    def _listing(self, call: Call, ws: str, kinds: str) -> Answer:
        check(kinds in _KINDS, f"no list of {kinds}")
        rows = []
        for key, record in self.records.items():
            if f"{key.partition(':')[0]}s" != kinds or record["product_id"] != ws:
                continue
            row = {"id": record["id"]}
            if "name" in record:
                row["name"] = record["name"]
            if kinds in ("features", "releases"):
                row["product_id"] = ws
            rows.append(row)
        # The list the faults and paging tricks are about.
        return self._listed(call, kinds, rows, main=kinds == "features" and ws == _HOME)

    @route("GET", "/api/v1/{kinds}/{number}")
    def _detail(self, call: Call, kinds: str, number: str) -> Answer:
        check(kinds in _KINDS, f"no records of {kinds}")
        record = self.records.get(f"{kinds[:-1]}:{number}")
        if record is None or record.get("vanished"):
            return Answer(404, json={"error": "Record not found."})
        if record.get("refused"):
            return Answer(403, json={"error": "simulated"})
        return Answer(200, json={kinds[:-1]: record})

    @route("GET", "/api/v1/{kinds}/{number}/comments", query=_PAGING)
    def _notes(self, call: Call, kinds: str, number: str) -> Answer:
        check(kinds in (*_KINDS, "requirements"), f"no comments of {kinds}")
        rows = self.comments.get(number)
        if rows is None:
            return Answer(403, json={"error": "simulated"})
        return self._listed(call, "comments", rows)


def _ids(name: str) -> int:
    return 500 + list(_ROLES).index(name)


SIMULATION = Aha
