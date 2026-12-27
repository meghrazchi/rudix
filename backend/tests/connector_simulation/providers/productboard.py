"""A Productboard workspace, as the REST API v2 documentation describes it."""
# ruff: noqa: RUF012

from __future__ import annotations

from typing import Any

from tests.connector_simulation.graph import stable_id
from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_REF = "https://developer.productboard.com/reference"
_API = "https://api.productboard.com/v2"
_TYPES = ("product", "component", "feature", "subfeature", "objective", "keyResult")
_TYPES += ("initiative", "releaseGroup", "release")
_SCORE = "0d9f5c1e-1111-4222-8333-944455556666"
Row = dict[str, Any]


def _failure(status: int, code: str) -> Answer:
    return Answer(status, json={"id": "req-1", "errors": [{"code": code, "title": "simulated"}]})


class Productboard(Service):
    key = "productboard"
    docs = tuple(
        f"{_REF}/{page}"
        for page in (
            *("listentities", "getentity", "listentityconfigurations", "listentityrelationships"),
            *("listnotes", "getnote", "pagination", "rate-limits", "response-field-control"),
        )
    )
    sign_in = SignIn(
        docs=(f"{_REF}/oauth-authorization-code",),
        authorize_url="https://app.productboard.com/oauth2/authorize",
        token_url="https://app.productboard.com/oauth2/token",
        scopes=("entities:read", "notes:read"),
        pkce=True,
        rotates=True,
        expires_in=86_400,
        revoke=Revoke("POST", "https://app.productboard.com/oauth2/revoke", "form"),
        answer=lambda: {"scope": "entities:read notes:read", "refresh_token_expires_in": 15552000},
    )
    api_hosts = frozenset({"api.productboard.com"})
    settings = {"include_notes": True}
    pages = 7
    main_route = "entities"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        # There is no list of deletions: the run after the next one is a full pass.
        "delete": Arrives.second,
        "access_lost": Arrives.second,
    }

    def seed(self) -> None:
        self.started = False
        self.rows: dict[str, Row] = {}
        self.notes: dict[str, Row] = {}
        self.broken: set[str] = set()
        self.product = self._entity("product", "Shop", "Everything we sell")
        self.component = self._entity("component", "Checkout", "Paying", parent=self.product)
        self.other = self._entity("component", "Search", "Finding", parent=self.product)
        self.first = self._entity("feature", "Cards", "Pay by card", parent=self.component)
        self.second = self._entity("feature", "Vouchers", "Redeem codes", parent=self.component)
        self.third = self._entity("subfeature", "Visa", "Visa first", parent=self.first)
        self._entity("objective", "Grow", "Sell more")
        self._entity("release", "Spring", "Ships in spring")
        self._entity("feature", "Forgotten", "archived long ago", archived=True, expected=False)
        self._note("Too slow", "The page takes ages")
        self.started = True

    # -- data ----------------------------------------------------------------------------

    def _moment(self) -> str:
        return millis(self.tick() if self.started else self.early())

    def _id(self, label: str) -> str:
        return stable_id(self.name, label, str(len(self.rows) + len(self.notes)))

    def _entity(
        self,
        kind: str,
        title: str,
        text: str,
        *,
        parent: str | None = None,
        archived: bool = False,
        expected: bool = True,
    ) -> str:
        item_id = self._id(title)
        moment = self._moment()
        fields: Row = {
            "name": self.own(title),
            "description": f"<p>{self.own(text)}</p>",
            "owner": {"id": self._id("olga"), "email": "[redacted]"},
            "archived": archived,
            "status": {"id": self._id("status"), "name": "In Progress"},
            "teams": [{"id": self._id("team"), "name": "Payments"}],
            _SCORE: 12.5,
        }
        self.rows[item_id] = {
            "id": item_id,
            "type": kind,
            "fields": fields,
            "parent": parent,
            "createdAt": moment,
            "updatedAt": moment,
        }
        if expected:
            self._expect(item_id)
        return item_id

    def _path(self, item_id: str) -> list[str]:
        names: list[str] = []
        parent = self.rows[item_id]["parent"]
        while parent in self.rows:
            names.insert(0, self.rows[parent]["fields"]["name"])
            parent = self.rows[parent]["parent"]
        return names

    def _expect(self, item_id: str) -> None:
        fields = self.rows[item_id]["fields"]
        parts = [fields.get("name", "")]
        if "description" in fields:
            parts.append(fields["description"].removeprefix("<p>").removesuffix("</p>"))
        if path := self._path(item_id):
            parts.append(" / ".join(path))
        title = fields.get("name") or f"Untitled {self.rows[item_id]['type']}"
        self.expected[f"entity:{item_id}"] = Expect(title, UNKNOWN, tuple(p for p in parts if p))

    def _note(self, title: str, text: str) -> str:
        item_id = self._id(title)
        moment = self._moment()
        self.notes[item_id] = {
            "id": item_id,
            "type": "textNote",
            "fields": {
                "name": self.own(title),
                "content": f"<p>{self.own(text)}</p>",
                "tags": [{"name": "feedback"}],
                "owner": {"id": self._id("olga"), "email": "[redacted]"},
                "archived": False,
                "processed": False,
            },
            "createdAt": moment,
            "updatedAt": moment,
        }
        self.expected[f"note:{item_id}"] = Expect(
            self.own(title), UNKNOWN, (self.own(title), self.own(text))
        )
        return item_id

    def add_item(self, title: str, text: str) -> str:
        return f"entity:{self._entity('feature', title, text, parent=self.component)}"

    def _touch(self, item_id: str, **fields: Any) -> None:
        self.rows[item_id]["fields"].update(fields)
        self.rows[item_id]["updatedAt"] = self._moment()

    def edit(self) -> None:
        self._touch(self.first, description=f"<p>{self.own('Pay by any card')}</p>")
        self._expect(self.first)

    def rename(self) -> None:
        self._touch(self.first, name=self.own("Card payments"))
        self._expect(self.first)
        self._expect(self.third)

    def move(self) -> None:
        self.rows[self.first]["parent"] = self.other
        self._touch(self.first)
        self._expect(self.first)
        self._expect(self.third)

    def delete(self) -> None:
        del self.rows[self.second]
        del self.expected[f"entity:{self.second}"]

    def access_lost(self) -> None:
        """A product limited to other people: its items are not found by this sign-in."""
        for item_id in (self.second, self.third):
            del self.rows[item_id]
            del self.expected[f"entity:{item_id}"]

    def add_sparse(self) -> None:
        item_id = self._id("sparse")
        self.rows[item_id] = {"id": item_id, "type": "feature", "fields": {}, "parent": None}
        self.expected[f"entity:{item_id}"] = Expect("Untitled feature", UNKNOWN, ("Feature",))

    def add_odd(self) -> None:
        orphan = self._entity("feature", "Orphan", "under something hidden", parent=self._id("x"))
        self._expect(orphan)
        self.rows["not-an-id"] = {
            "id": "not-an-id",
            "type": "feature",
            "fields": {},
            "parent": None,
        }

    # -- API -----------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        answer = _failure(429, "rateLimit")
        answer.headers["Retry-After"] = str(seconds)
        return answer

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.headers.get("accept") == "application/json", "Accept is required")

    def _links(self, path: str, following: str | None) -> Row:
        return {"next": f"{_API}/{path}?pageCursor={following}" if following else None}

    def _shown(self, row: Row) -> Row:
        parent = row["parent"]
        related = []
        if parent:
            kind = self.rows.get(parent, {}).get("type", "component")
            related.append({"type": "parent", "target": {"id": parent, "type": kind}})
        item_id = row["id"]
        shown = {name: value for name, value in row.items() if name != "parent"}
        shown["links"] = {
            "self": f"{_API}/entities/{item_id}",
            "html": f"https://{self.name}.productboard.com/detail/{item_id}",
        }
        shown["relationships"] = {"data": related, "links": {"next": None}}
        return shown

    @route("GET", "/v2/entities/configurations", optional=("pageCursor",))
    def _configurations(self, call: Call) -> Answer:
        score = {"id": _SCORE, "name": "Score", "schema": {"type": "number"}}
        data = [{"type": kind, "fields": {_SCORE: score}} for kind in _TYPES]
        return Answer(200, json={"data": data, "links": {"next": None}})

    @route("GET", "/v2/entities", query=("type[]",), optional=("pageCursor",))
    def _entities(self, call: Call) -> Answer:
        kind = call.query["type[]"]
        check(kind in _TYPES, f"an unknown type {kind}")
        rows = [self._shown(row) for row in self.rows.values() if row["type"] == kind]
        shown, following = self.paging.cut(
            f"entities-{kind}",
            rows,
            limit=2,
            token=call.query.get("pageCursor"),
            main=kind == "feature",
        )
        links = self._links("entities", following)
        return Answer(200, json={"data": shown, "links": links})

    @route("GET", "/v2/entities/{item}")
    def _entity_by_id(self, call: Call, item: str) -> Answer:
        if item in self.broken:
            return _failure(403, "auth.accessDenied")
        if item not in self.rows:
            return _failure(404, "resource.notFound")
        return Answer(200, json={"data": self._shown(self.rows[item])})

    @route("GET", "/v2/notes", optional=("pageCursor",))
    def _note_list(self, call: Call) -> Answer:
        rows = list(reversed(self.notes.values()))
        shown, following = self.paging.cut(
            "notes", rows, limit=2, token=call.query.get("pageCursor")
        )
        return Answer(200, json={"data": shown, "links": self._links("notes", following)})

    @route("GET", "/v2/notes/{item}")
    def _note_by_id(self, call: Call, item: str) -> Answer:
        if item not in self.notes:
            return _failure(404, "resource.notFound")
        return Answer(200, json={"data": self.notes[item]})


SIMULATION = Productboard
