"""A Dynamics 365 environment on Dataverse, read by an application user (client credentials)."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import Any
from urllib.parse import quote

from tests.connector_simulation.oauth import SignIn, SignInServer
from tests.connector_simulation.service import Arrives, Expect, Service, iso
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://learn.microsoft.com/en-us/power-apps/developer/data-platform/"
_LOGIN = "login.microsoftonline.com"
_API = "/api/data/v9.2/"
_FORMATTED = "OData.Community.Display.V1.FormattedValue"
_LIST = ("$select", "$filter", "$orderby", "$expand", "$skiptoken", "$deltatoken")
# Logical name -> entity set, primary key, columns.
_TABLES = {
    "knowledgearticle": (
        "knowledgearticles",
        "knowledgearticleid",
        "title articlepublicnumber languagelocaleid keywords description content statecode "
        "isrootarticle",
    ),
    "incident": (
        "incidents",
        "incidentid",
        "ticketnumber title statuscode prioritycode casetypecode description",
    ),
    "account": (
        "accounts",
        "accountid",
        "name accountnumber industrycode websiteurl address1_city address1_country description",
    ),
    "opportunity": (
        "opportunities",
        "opportunityid",
        "name statuscode estimatedvalue estimatedclosedate closeprobability currentsituation "
        "customerneed proposedsolution description",
    ),
    "annotation": (
        "annotations",
        "annotationid",
        "subject notetext objecttypecode objectid createdon",
    ),
}
_KINDS = {
    "knowledgearticle": "knowledge",
    "incident": "case",
    "account": "account",
    "opportunity": "opportunity",
}
_COMMON = "modifiedon owninguser owningteam owningbusinessunit"
_LOOKUPS = frozenset(
    {"owninguser", "owningteam", "owningbusinessunit", "languagelocaleid", "objectid"}
)
_BASIC, _LOCAL, _GLOBAL = 1, 2, 8
_TOKEN = re.compile(r"\s*(\(|\)|'[^']*'|[^\s()]+)")


def _condition(text: str) -> Callable[[dict[str, Any]], bool]:
    """The part of OData ``$filter`` that Dataverse documents for these columns."""
    tokens = _TOKEN.findall(text)
    check("".join(tokens) == re.sub(r"\s", "", text), "a filter that cannot be read")

    def value(token: str) -> Any:
        if token in ("null", "true", "false"):
            return {"null": None, "true": True, "false": False}[token]
        if token.startswith("'"):
            return token[1:-1]
        return int(token) if token.isdigit() else token

    def term() -> Callable[[dict[str, Any]], bool]:
        first = tokens.pop(0)
        if first == "(":
            inner = either()
            check(tokens.pop(0) == ")", "a bracket is not closed")
            return inner
        operator, right = tokens.pop(0), value(tokens.pop(0))
        check(operator in ("eq", "ne", "ge"), f"the operator {operator} is not used here")

        def holds(row: dict[str, Any]) -> bool:
            check(first in row, f"no column {first}")
            if operator == "ge":
                return datetime.fromisoformat(row[first]) >= datetime.fromisoformat(right)
            return bool((row[first] == right) == (operator == "eq"))

        return holds

    def both() -> Callable[[dict[str, Any]], bool]:
        parts = [term()]
        while tokens and tokens[0] == "and":
            tokens.pop(0)
            parts.append(term())
        return lambda row: all(part(row) for part in parts)

    def either() -> Callable[[dict[str, Any]], bool]:
        parts = [both()]
        while tokens and tokens[0] == "or":
            tokens.pop(0)
            parts.append(both())
        return lambda row: any(part(row) for part in parts)

    found = either()
    check(not tokens, "a filter with something behind it")
    return found


class ClientSecret(SignInServer):
    """An app registration: a secret gives tokens, there is no browser and no refresh."""

    def __init__(self, tag: str, spec: SignIn) -> None:
        super().__init__(tag, spec)
        self.tokens = 0
        self.renew()

    def renew(self) -> None:
        self.generation += 1
        self.active = True

    @property
    def client_secret(self) -> str:
        return f"simulated-placeholder-{self.tag}-{self.generation}-end"

    def end_access(self) -> None:
        self.active = False

    def secrets(self) -> list[str]:
        numbers = range(1, self.generation + 1)
        keys = [f"simulated-placeholder-{self.tag}-{number}-end" for number in numbers]
        return keys + [f"access-{self.tag}-{number}-end" for number in range(1, self.tokens + 1)]


class Dynamics(Service):
    key = "dynamics_365"
    docs = (
        f"{_DOCS}build-web-applications-server-server-s2s-authentication",
        f"{_DOCS}webapi/compose-http-requests-handle-errors",
        f"{_DOCS}webapi/query/overview",
        f"{_DOCS}webapi/query/page-results",
        f"{_DOCS}webapi/query/join-tables",
        f"{_DOCS}webapi/query-metadata-web-api",
        f"{_DOCS}use-change-tracking-synchronize-data-external-systems",
        f"{_DOCS}api-limits",
        f"{_DOCS}reference/entities/knowledgearticle",
        f"{_DOCS}webapi/reference/role",
        f"{_DOCS}webapi/reference/team",
        f"{_DOCS}webapi/reference/systemuser",
    )
    settings = {
        "record_types": ["knowledge", "case", "account", "opportunity"],
        "history_months": 1,
    }
    pages = 12
    main_route = "articles"
    narrows = True
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {"refresh": "client credentials have no refresh; the connector asks again"}

    def __init__(self, name: str) -> None:
        self.host = f"{name}.crm4.dynamics.com"
        self.api_hosts = frozenset({self.host, _LOGIN})
        self.mark = sum(name.encode()) + len(name) * 4096
        self.tenant = self.guid(1)
        self.sign_in = SignIn(
            docs=(f"{_DOCS}build-web-applications-server-server-s2s-authentication",),
            authorize_url="",
            token_url="",
            scopes=(),
            refresh_extra=None,
        )
        super().__init__(name)
        self.auth: ClientSecret = ClientSecret(name, self.sign_in)
        self.sign_in.keeps["service_account_json"] = self.key_fields()  # type: ignore[assignment]

    def guid(self, number: int) -> str:
        return f"{number:08x}-0000-4000-8000-{self.mark:012x}"

    def key_fields(self, wrong: str = "") -> dict[str, str]:
        return {
            "environment": self.host,
            "tenant_id": self.tenant,
            "client_id": self.guid(2),
            "client_secret": wrong or self.auth.client_secret,
        }

    # -- sign-in -----------------------------------------------------------------------

    def knows(self, call: Call) -> bool:
        return call.host == self.host or call.path.startswith(f"/{self.tenant}/")

    def answer(self, call: Call) -> Answer:
        if call.host == _LOGIN:
            check("authorization" not in call.headers, "the token is not for the sign-in")
            return self._token(call)
        return super().answer(call)

    def _token(self, call: Call) -> Answer:
        check(call.method == "POST", "tokens are asked for with POST")
        check(call.path == f"/{self.tenant}/oauth2/v2.0/token", "an unknown address")
        check(not call.query, "sign-in values belong in the body")
        form = dict(call.form)
        given = form.pop("client_secret", "")
        check(
            form
            == {
                "grant_type": "client_credentials",
                "client_id": self.guid(2),
                "scope": f"https://{self.host}/.default",
            },
            "the token request has other fields",
        )
        if not self.auth.active or given != self.auth.client_secret:
            text = "AADSTS7000215: Invalid client secret provided. simulated"
            return Answer(401, json={"error": "invalid_client", "error_description": text})
        self.auth.tokens += 1
        self.auth.access = f"access-{self.name}-{self.auth.tokens}-end"
        body = {"token_type": "Bearer", "expires_in": 3599, "access_token": self.auth.access}
        return Answer(200, json=body)

    def is_signed_in(self, call: Call) -> bool:
        return self.auth.active and super().is_signed_in(call)

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        check(call.method == "GET", "the connector only reads")
        check(call.headers.get("odata-version") == "4.0", "OData-Version is missing")
        check(call.headers.get("odata-maxversion") == "4.0", "OData-MaxVersion is missing")
        check(call.headers.get("if-none-match") == "null", "a cached answer could come")
        check(len(str(call.request.url)) < 32_768, "the address is too long")

    def unauthorized(self) -> Answer:
        return Answer(401, headers={"www-authenticate": "Bearer"}, content=b"")

    def rate_limited(self, seconds: int) -> Answer:
        message = "Number of requests exceeded the limit of 6000 over time window of 300 seconds."
        body = {"error": {"code": "0x80072322", "message": message}}
        return Answer(429, headers={"retry-after": str(seconds)}, json=body)

    # -- data ------------------------------------------------------------------------

    def seed(self) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = {name: [] for name in _TABLES}
        # (table, id, deleted), in the order the changes happened.
        self.log: list[tuple[str, str, bool]] = []
        self.serial = 100
        self.root, self.west, self.team = self.guid(10), self.guid(11), self.guid(12)
        self.vera, self.olga, self.gino, self.nils = (self.guid(n) for n in range(20, 24))
        self.names = {self.vera: "vera", self.olga: "olga", self.gino: "gino", self.nils: "nils"}
        self.all_role, self.west_role, self.own_role = (self.guid(n) for n in range(30, 33))
        self.user_roles = {
            self.vera: [self.all_role],
            self.olga: [self.west_role],
            self.gino: [self.own_role],
            self.nils: [],
        }
        self.live = False
        self.open_article = self._article(self.own("Opening hours"), self.own("Nine to five"))
        self.second_article = self._article(self.own("Shipping"), self.own("Three days"))
        self._article(self.own("Returns"), self.own("Two weeks"))
        self._article("Draft", "not published", statecode=0)
        self._article("Container", "the root row", isrootarticle=True)
        self._article(self.own("Refund rules"), self.own("Ask the boss"), unit=self.root)
        self._article(self.own("Escalation"), self.own("Call Vera"))
        self.first = self._case(self.own("Broken cup"), self.own("It leaks"))
        self._note("incident", self.first, self.own("New cup sent"))
        self.second = self._case(self.own("Wrong colour"), self.own("Blue, not red"))
        self._case(self.own("Late parcel"), self.own("Where is it?"), team=True)
        old = self._case("Long ago", "older than the history")
        self._row("incident", old)["modifiedon"] = "2001-01-01T00:00:00Z"
        del self.expected[old]
        self._add("account", {"name": self.own("Contoso"), "description": self.own("Big buyer")})
        self.deal = self._add(
            "opportunity", {"name": self.own("New shop"), "customerneed": self.own("40 cups")}
        )
        self.live = True

    def _time(self) -> str:
        return iso(self.tick() if self.live else self.early())

    def _people(self, *ids: str) -> frozenset[str]:
        return frozenset(self.person(self.names[user]) for user in ids)

    def _readers(self, row: dict[str, Any], *, noted: bool) -> frozenset[str]:
        found = {self.vera}
        if row["_owningbusinessunit_value"] == self.west and self.user_roles[self.olga]:
            found.add(self.olga)
        if not noted:
            # Gino and the team read their own records, but not all notes.
            found |= {self.gino} & {row["_owninguser_value"]}
            found |= {self.nils} if row["_owningteam_value"] else set()
        return self._people(*found)

    def _add(
        self, table: str, values: dict[str, Any], *, unit: str | None = None, team: bool = False
    ) -> str:
        """A row; expected in Rudix with its title and long text."""
        self.serial += 1
        _, key, columns = _TABLES[table]
        now = self._time()
        row: dict[str, Any] = {
            f"_{name}_value" if name in _LOOKUPS else name: None
            for name in f"{columns} {_COMMON}".split()
        }
        row |= {
            key: self.guid(self.serial),
            "modifiedon": now,
            "_owninguser_value": None if team else self.gino,
            "_owningteam_value": self.team if team else None,
            "_owningbusinessunit_value": unit or self.west,
            **values,
        }
        if table == "annotation":
            row["createdon"] = now
        self.rows[table].append(row)
        self._changed(table, row)
        if table == "annotation":
            return str(row[key])
        name = f"{_KINDS[table]}:{row[key]}"
        title = str(values.get("title") or values.get("name"))
        texts = (values.get("content"), values.get("description"), values.get("customerneed"))
        text = next(re.sub("<[^>]*>", "", str(entry)) for entry in texts if entry)
        prefix = {
            "knowledgearticle": "",
            "incident": f"Case CAS-{self.serial}: ",
            "account": "Account ",
            "opportunity": "Opportunity ",
        }[table]
        self.expected[name] = Expect(
            f"{prefix}{title}"[:255].strip(), self._readers(row, noted=False), (text,)
        )
        return name

    def _article(self, title: str, text: str, *, unit: str | None = None, **more: Any) -> str:
        values = {
            "title": title,
            "content": f"<p>{text}</p>",
            "statecode": 3,
            "isrootarticle": False,
            "_languagelocaleid_value": self.guid(3),
            **more,
        }
        item = self._add("knowledgearticle", values, unit=unit)
        if more:
            del self.expected[item]
        return item

    def _case(self, title: str, text: str, *, team: bool = False) -> str:
        number = f"CAS-{self.serial + 1}"
        values = {"title": title, "description": text, "ticketnumber": number, "statuscode": 1}
        return self._add("incident", values, team=team)

    def _note(self, table: str, item: str, text: str) -> None:
        parent = item.partition(":")[2]
        values = {"notetext": text, "objecttypecode": table, "_objectid_value": parent}
        self._add("annotation", values)
        want = self.expected[item]
        readers = self._readers(self._row(table, item), noted=True)
        self.expected[item] = Expect(want.title, readers, (*want.text, text))

    def _row(self, table: str, item: str) -> dict[str, Any]:
        key = _TABLES[table][1]
        return next(row for row in self.rows[table] if row[key] == item.partition(":")[2])

    def _changed(self, table: str, row: dict[str, Any], *, deleted: bool = False) -> None:
        self.log.append((table, row[_TABLES[table][1]], deleted))

    def _update(self, table: str, item: str, **values: Any) -> dict[str, Any]:
        row = self._row(table, item)
        row.update(values, modifiedon=self._time())
        self._changed(table, row)
        return row

    def add_item(self, title: str, text: str) -> str:
        return self._article(title, text)

    def new(self) -> None:
        super().new()
        self._case(self.own("New case"), self.own("just opened"))
        self._add("opportunity", {"name": self.own("Late deal"), "description": self.own("soon")})

    def edit(self) -> None:
        text = self.own("Ten to four")
        self._update("knowledgearticle", self.open_article, content=f"<p>{text}</p>")
        want = self.expected[self.open_article]
        self.expected[self.open_article] = Expect(want.title, want.readers, (text,))
        # A note does not touch its case.
        self._note("incident", self.first, self.own("It arrived"))
        self._update("opportunity", self.deal, customerneed=self.own("50 cups"))
        want = self.expected[self.deal]
        self.expected[self.deal] = Expect(want.title, want.readers, (self.own("50 cups"),))

    def rename(self) -> None:
        name = self.own("Another name")
        self._update("knowledgearticle", self.open_article, title=name)
        want = self.expected[self.open_article]
        self.expected[self.open_article] = Expect(name, want.readers, (*want.text, name))
        self._update("opportunity", self.deal, name=name)
        want = self.expected[self.deal]
        self.expected[self.deal] = Expect(f"Opportunity {name}", want.readers, want.text)

    def move(self) -> None:
        """An article goes to another business unit, a second one is archived, and a case gets
        another owner."""
        row = self._update(
            "knowledgearticle", self.open_article, _owningbusinessunit_value=self.root
        )
        want = self.expected[self.open_article]
        self.expected[self.open_article] = Expect(
            want.title, self._readers(row, noted=False), want.text
        )
        self._update("knowledgearticle", self.second_article, statecode=5)
        del self.expected[self.second_article]
        row = self._update(
            "incident", self.second, _owninguser_value=None, _owningteam_value=self.team
        )
        want = self.expected[self.second]
        self.expected[self.second] = Expect(want.title, self._readers(row, noted=False), want.text)

    def delete(self) -> None:
        for table, item in (("knowledgearticle", self.open_article), ("incident", self.second)):
            row = self._row(table, item)
            self.rows[table].remove(row)
            self._changed(table, row, deleted=True)
            del self.expected[item]
        # Dataverse also names rows that were never ours.
        self.log.append(("knowledgearticle", self.guid(999), True))

    def access_lost(self) -> None:
        self.user_roles[self.olga] = []
        gone = {self.person("olga")}
        for item, want in self.expected.items():
            self.expected[item] = Expect(want.title, frozenset(want.readers) - gone, want.text)

    def restricts(self) -> str:
        return self.open_article

    def restrict(self) -> str:
        secret = self.own("Secret price")
        row = self._update(
            "knowledgearticle",
            self.open_article,
            content=f"<p>{secret}</p>",
            _owningbusinessunit_value=self.root,
        )
        want = self.expected[self.open_article]
        self.expected[self.open_article] = Expect(
            want.title, self._readers(row, noted=False), (secret,)
        )
        return secret

    def add_sparse(self) -> None:
        item = self._article("Bare", self.own("no title"))
        self._row("knowledgearticle", item).update(title=None, _languagelocaleid_value=None)
        want = self.expected[item]
        title = f"Article {item.partition(':')[2]}"
        self.expected[item] = Expect(title, want.readers, want.text)

    def add_odd(self) -> None:
        odd = self._article(self.own("Odd"), self.own("readable"))
        body = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self._row("knowledgearticle", odd)["content"] = body
        # A record whose owner cannot be told is closed for everybody.
        lost = self._article(self.own("Ownerless"), self.own("nobody knows"))
        self._row("knowledgearticle", lost)["_owningbusinessunit_value"] = None
        want = self.expected[lost]
        self.expected[lost] = Expect(want.title, "unknown", want.text)

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def _prefer(call: Call) -> dict[str, str]:
        pairs = (part.partition("=") for part in call.headers.get("prefer", "").split(",") if part)
        found = {name.strip(): value.strip('"') for name, _, value in pairs}
        known = {"odata.maxpagesize", "odata.track-changes", "odata.include-annotations"}
        check(found.keys() <= known, "an unknown preference")
        return found

    def _link(self, call: Call, **values: str) -> str:
        """The same address again, with a cookie, as Dataverse sends it."""
        query = {**call.query, **{f"${name}": value for name, value in values.items()}}
        text = "&".join(f"{name}={quote(value)}" for name, value in query.items())
        return f"https://{self.host}{quote(call.path)}?{text}"

    def _page(
        self, call: Call, rows: list[dict[str, Any]], *, main: bool = False, delta: bool = False
    ) -> Answer:
        prefer = self._prefer(call)
        size = int(prefer.get("odata.maxpagesize", "5000"))
        check(1 <= size <= 5000, "odata.maxpagesize is at most 5000")
        listing = repr({name: call.query[name] for name in call.query if name != "$skiptoken"})
        shown, token = self.paging.cut(
            listing, rows, limit=size, token=call.query.get("$skiptoken"), main=main
        )
        body: dict[str, Any] = {
            "@odata.context": f"https://{self.host}{_API}$metadata",
            "value": shown,
        }
        if token:
            body["@odata.nextLink"] = self._link(call, skiptoken=token)
        elif delta:
            here = f"https://{self.host}{call.path}"
            select = quote(call.query.get("$select", ""))
            query = f"$select={select}&$deltatoken={len(self.log)}%2112%2f27%2f2026"
            body["@odata.deltaLink"] = f"{here}?{query}"
        return Answer(200, json=body)

    def _shape(self, call: Call, row: dict[str, Any], *, extra: tuple[str, ...] = ()) -> Any:
        """Only the chosen columns, with their display text when it was asked for."""
        names = call.query["$select"].split(",")
        for name in names:
            check(name in row, f"no column {name}")
        shown = {"@odata.etag": 'W/"1"', **{name: row[name] for name in (*names, *extra)}}
        if self._prefer(call).get("odata.include-annotations") == _FORMATTED:
            for name in names:
                if name in ("statuscode", "_languagelocaleid_value") and row[name] is not None:
                    text = "English" if name.startswith("_") else "In Progress"
                    shown[f"{name}@{_FORMATTED}"] = text
        return shown

    def _table(self, call: Call, table: str, *, main: bool = False) -> Answer:
        _, key, _ = _TABLES[table]
        rows, query = self.rows[table], call.query
        if "$deltatoken" in query:
            seen = int(query["$deltatoken"].partition("!")[0])
            latest = {row_id: gone for name, row_id, gone in self.log[seen:] if name == table}
            by_id = {row[key]: row for row in rows}
            changes = [
                {
                    "@odata.context": f"https://{self.host}{_API}$metadata#x/$deletedEntity",
                    "id": row_id,
                    "reason": "deleted",
                }
                if gone
                else self._shape(call, by_id[row_id])
                for row_id, gone in latest.items()
            ]
            return self._page(call, changes, delta=True)
        if "odata.track-changes" in self._prefer(call):
            check(table != "opportunity", "change tracking is off for this table")
            banned = {"$filter", "$orderby", "$expand", "$top"}
            check(not banned & query.keys(), "not possible with change tracking")
            return self._page(call, [self._shape(call, row) for row in rows], delta=True)
        if "$filter" in query:
            holds = _condition(query["$filter"])
            rows = [row for row in rows if holds(row)]
        check(query.get("$orderby") in (None, key), "an order without a unique column")
        rows = sorted(rows, key=lambda row: str(row[key]))
        return self._page(call, [self._shape(call, row) for row in rows], main=main)

    @route("GET", f"{_API}knowledgearticles", query=("$select",), optional=_LIST)
    def _articles(self, call: Call) -> Answer:
        return self._table(call, "knowledgearticle", main="$orderby" in call.query)

    @route("GET", f"{_API}incidents", query=("$select",), optional=_LIST)
    def _incidents(self, call: Call) -> Answer:
        return self._table(call, "incident")

    @route("GET", f"{_API}accounts", query=("$select",), optional=_LIST)
    def _accounts(self, call: Call) -> Answer:
        return self._table(call, "account")

    @route("GET", f"{_API}opportunities", query=("$select",), optional=_LIST)
    def _opportunities(self, call: Call) -> Answer:
        return self._table(call, "opportunity")

    @route("GET", f"{_API}annotations", query=("$select",), optional=_LIST)
    def _annotations(self, call: Call) -> Answer:
        return self._table(call, "annotation")

    @route(
        "GET",
        f"{_API}EntityDefinitions(LogicalName='{{name}}')",
        query=("$select",),
        optional=("$expand",),
    )
    def _definition(self, call: Call, name: str) -> Answer:
        if name not in _TABLES:
            return Answer(404, json={"error": {"code": "0x80060888", "message": "simulated"}})
        check(not self._prefer(call), "no preferences here")
        numbers = list(_TABLES)
        privileges = [
            {"PrivilegeId": self.guid(50 + 2 * numbers.index(name)), "PrivilegeType": "Read"},
            {"PrivilegeId": self.guid(51 + 2 * numbers.index(name)), "PrivilegeType": "Write"},
        ]
        attributes = [
            {
                "LogicalName": column,
                "IsSecured": column == "websiteurl",
                "IsValidForRead": True,
                "MetadataId": self.guid(4),
            }
            for column in f"{_TABLES[name][2]} {_COMMON}".split()
        ]
        body = {
            "MetadataId": self.guid(5),
            "ChangeTrackingEnabled": name != "opportunity",
            "OwnershipType": "UserOwned",
            "Privileges": privileges,
            "Attributes": attributes,
        }
        return Answer(200, json=body)

    # -- people and roles ----------------------------------------------------------------

    def _plain(self, call: Call, rows: list[dict[str, Any]], *expanded: str) -> Answer:
        if "$filter" in call.query:
            holds = _condition(call.query["$filter"])
            rows = [row for row in rows if holds(row)]
        for name in expanded:
            check(f"{name}($select=" in call.query.get("$expand", ""), f"{name} is not asked for")
        return self._page(call, [self._shape(call, row, extra=expanded) for row in rows])

    @route("GET", f"{_API}businessunits", query=("$select",), optional=_LIST)
    def _units(self, call: Call) -> Answer:
        rows = [
            {"businessunitid": unit, "_parentbusinessunitid_value": above, "isdisabled": False}
            for unit, above in ((self.root, None), (self.west, self.root))
        ]
        return self._plain(call, rows)

    @route("GET", f"{_API}roles", query=("$select",), optional=_LIST)
    def _roles(self, call: Call) -> Answer:
        rows = [
            {
                "roleid": role,
                "isinherited": 0,
                "_businessunitid_value": unit,
                "_parentrootroleid_value": role,
            }
            for role, unit in (
                (self.all_role, self.root),
                (self.west_role, self.west),
                (self.own_role, self.west),
            )
        ]
        return self._plain(call, rows)

    @route("GET", f"{_API}roleprivilegescollection", query=("$select",), optional=_LIST)
    def _role_privileges(self, call: Call) -> Answer:
        rows = []
        for number, table in enumerate(_TABLES):
            note = table == "annotation"
            for role, depth in (
                (self.all_role, _GLOBAL),
                (self.west_role, _GLOBAL if note else _LOCAL),
                (self.own_role, _BASIC),
            ):
                rows.append(
                    {
                        "roleid": role,
                        "privilegeid": self.guid(50 + 2 * number),
                        "privilegedepthmask": depth,
                        "recordfilterid": None,
                    }
                )
        return self._plain(call, rows)

    @route("GET", f"{_API}systemusers", query=("$select",), optional=_LIST)
    def _users(self, call: Call) -> Answer:
        rows = [
            {
                "systemuserid": user,
                "_businessunitid_value": self.west,
                "isdisabled": False,
                "accessmode": 0,
                "applicationid": None,
                "islicensed": True,
                "domainname": self.person(name),
                "internalemailaddress": self.person(name.title()),
                "systemuserroles_association": [{"roleid": r} for r in self.user_roles[user]],
            }
            for user, name in self.names.items()
        ]
        return self._plain(call, rows, "systemuserroles_association")

    @route("GET", f"{_API}teams", query=("$select",), optional=_LIST)
    def _teams(self, call: Call) -> Answer:
        row = {
            "teamid": self.team,
            "teamtype": 0,
            "_businessunitid_value": self.west,
            "teamroles_association": [{"roleid": self.own_role}],
            "teammembership_association": [{"systemuserid": self.nils}],
        }
        names = ("teamroles_association", "teammembership_association")
        return self._plain(call, [row], *names)


SIMULATION = Dynamics
