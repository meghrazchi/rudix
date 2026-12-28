"""A HubSpot account."""
# ruff: noqa: RUF012

from __future__ import annotations

from datetime import datetime
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import Arrives, Expect, Service, millis
from tests.connector_simulation.wire import Answer, Call, check, route

_SPEC = "https://github.com/HubSpot/HubSpot-public-api-spec-collection/tree/main/PublicApiSpecs/"
V = "2026-09"
_NAMES = {"companies": "name", "deals": "dealname", "tickets": "subject"}
_BODIES = {"companies": "description", "deals": "description", "tickets": "content"}
_NO_TOKEN = "the connector asks for ids above the last one, so it uses no paging token"


class HubSpot(Service):
    key = "hubspot"
    docs = (
        f"{_SPEC}CRM/Objects (2026-09)",
        f"{_SPEC}CRM/Associations (2026-09)",
        f"{_SPEC}CRM/Crm Owners (2026-09)",
        f"{_SPEC}CRM/Properties (2026-09)",
        f"{_SPEC}Settings/User Provisioning (2026-09)",
        "https://developers.hubspot.com/docs/developer-tooling/platform/usage-guidelines",
    )
    sign_in = SignIn(
        docs=(f"{_SPEC}Auth/Oauth (2026-09)",),
        authorize_url="https://app.hubspot.com/oauth/authorize",
        token_url=f"https://api.hubapi.com/oauth/{V}/token",
        scopes=(
            "oauth",
            "crm.objects.companies.read",
            "crm.objects.deals.read",
            "crm.objects.tickets.read",
            "crm.objects.owners.read",
            "crm.objects.users.read",
        ),
        expires_in=1800,
        revoke=Revoke("POST", f"https://api.hubapi.com/oauth/{V}/token/revoke", "form"),
        answer=lambda: {"hub_id": 62515},
        keeps={"hub_id": "62515"},
    )
    api_hosts = frozenset({"api.hubapi.com"})
    pages = 5
    main_route = "search"
    # The daily limit names no time; the connector looks again after an hour.
    long_wait = 3600
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "move": "records are in no folder",
        "endless_pages": _NO_TOKEN,
        "empty_page": _NO_TOKEN,
        "repeated_item": _NO_TOKEN,
    }

    def seed(self) -> None:
        self.records: dict[str, dict[str, dict[str, Any]]] = {
            kind: {} for kind in ("companies", "deals", "tickets", "notes")
        }
        self.archived: dict[str, list[dict[str, Any]]] = {kind: [] for kind in self.records}
        self.links: dict[str, tuple[str, str]] = {}
        self.admins = {"500": "vera", "501": "olga"}
        self.next_id = 9000
        self.first = self._record("companies", self.own("Acme"), self.own("Makes anvils"))
        self.second = self._record("companies", self.own("Bolt"), self.own("Makes bolts"))
        self._record("companies", self.own("Cog"), self.own("Makes cogs"))
        self._record("deals", self.own("Big order"), self.own("100 anvils"))
        ticket = self._record("tickets", self.own("Late"), self.own("Where is it?"))
        for number in range(3):
            self._note(ticket, self.own(f"called {number}"))

    # -- data ------------------------------------------------------------------------

    def _time(self) -> str:
        return millis(self.tick() if hasattr(self, "first") else self.early())

    def _record(self, kind: str, title: str, text: str) -> str:
        self.next_id += 1
        record_id, now = str(self.next_id), self._time()
        self.records[kind][record_id] = {
            _NAMES[kind]: title,
            _BODIES[kind]: text,
            "hubspot_owner_id": "7",
            "hs_lastmodifieddate": now,
            "createdate": now,
        }
        item_id = f"{kind}:{record_id}"
        readers = frozenset(self.person(name) for name in self.admins.values())
        shown = " ".join(title.split())
        self.expected[item_id] = Expect(shown, readers, (text, "Olga Owner"))
        return item_id

    def _note(self, item_id: str, text: str) -> None:
        self.next_id += 1
        now = self._time()
        self.records["notes"][str(self.next_id)] = {
            "hs_note_body": f"<p>{text}</p>",
            "hs_timestamp": now,
            "hs_lastmodifieddate": now,
            "hubspot_owner_id": "7",
        }
        kind, _, record_id = item_id.partition(":")
        self.links[str(self.next_id)] = (kind, record_id)
        want = self.expected[item_id]
        self.expected[item_id] = Expect(want.title, want.readers, (*want.text, text))

    def _change(self, item_id: str, **properties: str) -> None:
        kind, _, record_id = item_id.partition(":")
        self.records[kind][record_id].update(properties, hs_lastmodifieddate=self._time())

    def add_item(self, title: str, text: str) -> str:
        return self._record("tickets", title, text)

    def edit(self) -> None:
        """A changed record, and a new note, which changes only the note."""
        self._change(self.first, description=self.own("Makes hammers"))
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, want.readers, (self.own("Makes hammers"),))
        self._note(self.second, self.own("bought more"))

    def rename(self) -> None:
        self._change(self.first, name=self.own("Acme Group"))
        want = self.expected[self.first]
        self.expected[self.first] = Expect(self.own("Acme Group"), want.readers, want.text)

    def delete(self) -> None:
        kind, _, record_id = self.second.partition(":")
        del self.records[kind][record_id], self.expected[self.second]
        self.archived[kind].append({"id": record_id, "archivedAt": self._time()})

    def access_lost(self) -> None:
        del self.admins["501"]
        for item_id, want in self.expected.items():
            self.expected[item_id] = Expect(want.title, frozenset({self.person("vera")}), want.text)

    def add_sparse(self) -> None:
        item_id = self._record("deals", "", "")
        kind, _, record_id = item_id.partition(":")
        record = self.records[kind][record_id]
        for name in ("dealname", "description", "hubspot_owner_id"):
            record[name] = None
        readers = self.expected[item_id].readers
        self.expected[item_id] = Expect(f"Deal {record_id}", readers, ("Deal",))

    def add_odd(self) -> None:
        self._record("deals", self.own("Odd <b>& strange"), self.own("text"))
        odd = f"deals:{self.next_id}"
        self._change(odd, closedate="not a date", amount="NaN", hubspot_owner_id="999")
        readers = self.expected[odd].readers
        self.expected[odd] = Expect(self.own("Odd & strange"), readers, (self.own("text"),))
        self._note(odd, "x" * 30_000)
        self.expected[odd] = Expect(self.own("Odd & strange"), readers, (self.own("text"),))

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        policy = "DAILY" if seconds > 10 else "TEN_SECONDLY_ROLLING"
        headers = {"x-hubspot-ratelimit-interval-milliseconds": str(seconds * 1000)}
        body = {"status": "error", "errorType": "RATE_LIMIT", "policyName": policy}
        return Answer(429, headers=headers, json={**body, "message": "You have reached a limit."})

    def unauthorized(self) -> Answer:
        body = {"status": "error", "category": "EXPIRED_AUTHENTICATION", "message": "expired"}
        return Answer(401, json=body)

    def _page(self, call: Call, name: str, rows: list[Any], default: int) -> Answer:
        limit = int(call.query.get("limit", str(default)))
        check(1 <= limit <= 100, "limit is at most 100")
        shown, following = self.paging.cut(name, rows, limit=limit, token=call.query.get("after"))
        paging = {"paging": {"next": {"after": following}}} if following else {}
        return Answer(200, json={"results": shown, **paging})

    def _shown(self, record_id: str, record: dict[str, Any], names: list[str]) -> dict[str, Any]:
        wanted = {name: record.get(name) for name in names}
        created = record.get("createdate") or record["hs_lastmodifieddate"]
        times = {"createdAt": created, "updatedAt": record["hs_lastmodifieddate"]}
        return {"id": record_id, "properties": wanted, "archived": False, **times}

    @route("POST", f"/crm/objects/{V}/{{kind}}/search")
    def _search(self, call: Call, kind: str) -> Answer:
        ask = call.json
        known = {"filterGroups", "sorts", "properties", "limit", "after", "query"}
        check(set(ask) <= known, f"unknown search fields {sorted(set(ask) - known)}")
        check(1 <= ask["limit"] <= 200, "limit is at most 200")
        check(ask["sorts"] == ["hs_object_id"], "an order the simulation does not know")
        check(len(ask["filterGroups"]) == 1, "one group of filters")
        above, since = 0, 0
        for rule in ask["filterGroups"][0]["filters"]:
            asked = (rule["propertyName"], rule["operator"])
            check(isinstance(rule["value"], str), "a filter value is text")
            if asked == ("hs_object_id", "GT"):
                above = int(rule["value"])
            else:
                check(asked == ("hs_lastmodifieddate", "GTE"), f"an unknown filter {asked}")
                since = int(rule["value"])
        rows = [
            self._shown(record_id, record, ask["properties"])
            for record_id, record in sorted(self.records[kind].items())
            if int(record_id) > above
            and datetime.fromisoformat(record["hs_lastmodifieddate"]).timestamp() * 1000 >= since
        ]
        shown, following = self.paging.cut("search", rows, limit=ask["limit"], token=None)
        paging = {"paging": {"next": {"after": following}}} if following else {}
        return Answer(200, json={"total": len(rows), "results": shown, **paging})

    def _inputs(self, call: Call, *names: str) -> list[dict[str, str]]:
        check(set(call.json) == {"inputs", *names}, f"unknown fields {sorted(call.json)}")
        inputs: list[dict[str, str]] = call.json["inputs"]
        check(1 <= len(inputs) <= 100, "a batch has 1 to 100 inputs")
        return inputs

    @staticmethod
    def _batch(rows: list[Any], errors: list[Any]) -> Answer:
        body: dict[str, Any] = {"status": "COMPLETE", "results": rows}
        if errors:
            body.update(numErrors=len(errors), errors=errors)
        return Answer(207 if errors else 200, json=body)

    @route("POST", f"/crm/objects/{V}/{{kind}}/batch/read")
    def _read(self, call: Call, kind: str) -> Answer:
        rows, errors = [], []
        for entry in self._inputs(call, "properties"):
            record = self.records[kind].get(entry["id"])
            if record is None:
                errors.append({"status": "error", "category": "OBJECT_NOT_FOUND"})
            else:
                rows.append(self._shown(entry["id"], record, call.json["properties"]))
        return self._batch(rows, errors)

    @route("POST", f"/crm/associations/{V}/{{source}}/{{target}}/batch/read")
    def _associations(self, call: Call, source: str, target: str) -> Answer:
        rows, errors = [], []
        for entry in self._inputs(call):
            check(set(entry) <= {"id", "after"}, "unknown input fields")
            if source == "notes":
                kind, parent = self.links.get(entry["id"], ("", ""))
                found = [parent] if kind == target else []
            else:
                here = (source, entry["id"])
                found = [note for note, parent in self.links.items() if parent == here]
                found = [note for note in found if note in self.records["notes"]]
            if not found:
                code = "crm.associations.NO_ASSOCIATIONS_FOUND"
                errors.append({"category": "OBJECT_NOT_FOUND", "subCategory": code})
                continue
            name = f"{source} {target} {entry['id']}"
            shown, following = self.paging.cut(name, found, limit=2, token=entry.get("after"))
            row: dict[str, Any] = {
                "from": {"id": entry["id"]},
                "to": [{"toObjectId": value, "associationTypes": []} for value in shown],
            }
            if following:
                row["paging"] = {"next": {"after": following}}
            rows.append(row)
        return self._batch(rows, errors)

    @route(
        "GET",
        f"/crm/objects/{V}/{{kind}}",
        optional=("after", "archived", "associations", "limit", "properties"),
    )
    def _objects(self, call: Call, kind: str) -> Answer:
        if kind == "users":
            names = call.query["properties"].split(",")
            known = {"hs_deactivated": "false", "hs_internal_user_id": ""}
            check(set(names) <= set(known), "unknown user properties")
            rows = [
                {"id": f"9{user}", "properties": {**known, "hs_internal_user_id": user}}
                for user in ("500", "501")
            ]
            return self._page(call, "users", rows, 10)
        check(call.query.get("archived") == "true", "records are found with the search")
        return self._page(call, f"archived {kind}", self.archived[kind], 10)

    @route("GET", f"/crm/properties/{V}/{{kind}}")
    def _properties(self, call: Call, kind: str) -> Answer:
        names = {_NAMES[kind]: "Name", _BODIES[kind]: "Description"}
        rows = [{"name": name, "label": label, "options": []} for name, label in names.items()]
        return Answer(200, json={"results": rows})

    @route("GET", f"/crm/owners/{V}/{{owner}}", optional=("archived", "idProperty"))
    def _owner(self, call: Call, owner: str) -> Answer:
        if owner != "7" or call.query.get("archived") == "true":
            return Answer(404, json={"status": "error", "category": "OBJECT_NOT_FOUND"})
        return Answer(200, json={"id": "7", "firstName": "Olga", "lastName": "Owner"})

    @route("GET", f"/settings/users/{V}", optional=("after", "limit"))
    def _users(self, call: Call) -> Answer:
        rows = [
            {
                "id": user,
                "email": self.person(name),
                "roleIds": [],
                "superAdmin": user in self.admins,
            }
            for user, name in (("500", "vera"), ("501", "olga"))
        ]
        return self._page(call, "settings users", rows, 100)


SIMULATION = HubSpot
