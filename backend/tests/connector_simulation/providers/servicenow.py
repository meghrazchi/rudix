"""A ServiceNow instance with two knowledge bases and an incident table."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from tests.connector_simulation.oauth import SignIn
from tests.connector_simulation.service import Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_DOCS = "https://www.servicenow.com/docs/r"
_TERM = re.compile(r"([a-z_.]+)(>=|=|>|IN)(.+)")
_LISTS = ("user", "group", "role", "company", "department", "location")
_ROW = ("sys_id", "sys_updated_on", "sys_created_on")
_LINK = ("kb_knowledge_base", "user_criteria")
_RULES = ("can_read_user_criteria", "cannot_read_user_criteria", "roles", "sys_domain")
# Columns of the tables; ServiceNow drops an unknown name without a word, so it fails here.
_COLUMNS: dict[str, tuple[str, ...]] = {
    "kb_knowledge": (
        *("number", "short_description", "text", "wiki", "article_type", "kb_category"),
        *("kb_knowledge_base", "workflow_state", "valid_to", *_RULES),
    ),
    "incident": (
        *("number", "short_description", "sys_domain", "caller_id", "opened_by", "comments"),
        *("state", "priority", "category", "cmdb_ci", "close_code", "opened_at"),
        *("description", "close_notes"),
    ),
    "kb_knowledge_base": ("active", "sys_domain", "kb_version"),
    "kb_uc_can_read_mtom": _LINK,
    "kb_uc_cannot_read_mtom": _LINK,
    "user_criteria": (*_LISTS, "active", "advanced", "match_all"),
    "sys_user": ("active", "email", "company", "department", "location"),
    "sys_user_grmember": ("user", "group", "user.active", "user.email"),
    "sys_user_has_role": ("user", "role", "role.name", "state", "user.active", "user.email"),
    "sys_audit_delete": ("tablename", "documentkey"),
}
_PEOPLE = {1: "olga", 2: "vera", 3: "gino", 4: "ines"}
_MOST = 32 * 1024 * 1024


def _id(number: int) -> str:
    return f"{number:032x}"


def _reads(table: str) -> Callable[..., Answer]:
    """The Table API of one table, as a route of its own."""

    def handler(self: ServiceNow, call: Call) -> Answer:
        return self.read(table, call)

    handler.__name__ = table
    marked: Callable[..., Answer] = route(
        "GET",
        f"/api/now/v2/table/{table}",
        query=("sysparm_query", "sysparm_fields", "sysparm_limit"),
        optional=(
            "sysparm_display_value",
            "sysparm_exclude_reference_link",
            "sysparm_suppress_pagination_header",
        ),
    )(handler)
    return marked


class ServiceNow(Service):
    key = "servicenow"
    docs = (
        f"{_DOCS}/api-reference/rest-apis/c_TableAPI.html",
        f"{_DOCS}/api-reference/rest-api-explorer/inbound-REST-API-rate-limiting.html",
        f"{_DOCS}/servicenow-platform/knowledge-management/user-access-knowledge.html",
    )
    settings = {"ticket_reader_roles": ["itil"], "trust_user_emails": True, "history_months": 1}
    pages = 5
    main_route = "kb_knowledge"
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "endless_pages": "the connector goes on from the last record; there is no paging token",
        "repeated_item": "the connector goes on from the last record; there is no paging token",
        "empty_page": "part of every test here: a page of records the account may not see",
    }

    kb_knowledge = _reads("kb_knowledge")
    incident = _reads("incident")
    kb_knowledge_base = _reads("kb_knowledge_base")
    kb_uc_can_read_mtom = _reads("kb_uc_can_read_mtom")
    kb_uc_cannot_read_mtom = _reads("kb_uc_cannot_read_mtom")
    user_criteria = _reads("user_criteria")
    sys_user = _reads("sys_user")
    sys_user_grmember = _reads("sys_user_grmember")
    sys_user_has_role = _reads("sys_user_has_role")
    sys_audit_delete = _reads("sys_audit_delete")

    def __init__(self, name: str) -> None:
        # Every customer has a host of its own.
        host = f"{name}.service-now.com"
        self.connect = {"instance": name}
        self.api_hosts = frozenset({host})
        self.sign_in = SignIn(
            docs=(
                f"{_DOCS}/zurich/platform-security/authentication/authorization-workflow.html",
                f"{_DOCS}/api-reference/rest-api-explorer/r_RESTOAuthExample.html",
            ),
            authorize_url=f"https://{host}/oauth_auth.do",
            token_url=f"https://{host}/oauth_token.do",
            # Scopes are set on the application in ServiceNow.
            scopes=(),
            exchange_extra=("state",),
            expires_in=1799,
            answer=lambda: {"scope": "useraccount"},
        )
        super().__init__(name)

    def seed(self) -> None:
        self.tables: dict[str, list[dict[str, str]]] = {name: [] for name in _COLUMNS}
        self.hidden: set[str] = set()
        self.count = 100
        for number, name in _PEOPLE.items():
            active = "false" if name == "ines" else "true"
            self._add("sys_user", number, active=active, email=self.person(name))
        for user in (1, 2, 4):
            self._member("sys_user_grmember", user, group=_id(50))
        self._member("sys_user_has_role", 2, role=_id(60), **{"role.name": "itil"})
        for number, field, value in ((31, "group", 50), (32, "user", 3), (33, "user", 2)):
            lists = {**dict.fromkeys(_LISTS, ""), field: _id(value)}
            flags = {"active": "true", "advanced": "false", "match_all": "false"}
            self._add("user_criteria", number, **lists, **flags)
        for base, criterion in ((21, 31), (22, 32)):
            self._add("kb_knowledge_base", base, active="true", sys_domain="global", kb_version="3")
            link = {"kb_knowledge_base": _id(base), "user_criteria": _id(criterion)}
            self._add("kb_uc_can_read_mtom", base + 20, **link)
        team = frozenset({self.person("olga"), self.person("vera")})
        self.first = self._article("Travel", "Book by train", team)
        for _ in range(3):
            # More records the account may not see than fit on a page.
            self.hidden.add(self._article("Hidden", "never sent").partition(":")[2])
        only_olga = frozenset({self.person("olga")})
        self.second = self._article(
            "Bonus", "Ten percent", only_olga, cannot_read_user_criteria=_id(33)
        )
        self._article("Draft", "not published", workflow_state="draft")
        self._article("Old", "no longer valid", valid_to="2020-01-01")
        self._article("Garage", "Level two", frozenset({self.person("gino")}), base=22)
        self.ticket = self._incident("Printer", "It is on fire", caller=3)
        self._incident("Laptop", "Screen is black", caller=4)

    # -- data ------------------------------------------------------------------------

    def _time(self) -> str:
        moment = self.tick() if hasattr(self, "ticket") else self.early()
        return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")

    def _add(self, table: str, number: int, /, **values: str) -> str:
        now = self._time()
        row = {"sys_id": _id(number), "sys_updated_on": now, "sys_created_on": now}
        self.tables[table].append({**dict.fromkeys(_COLUMNS[table], ""), **row, **values})
        return f"{table}:{_id(number)}"

    def _member(self, table: str, user: int, **values: str) -> None:
        self.count += 1
        person = self.tables["sys_user"][user - 1]
        joined = {f"user.{name}": person[name] for name in ("active", "email")}
        state = {"state": "active"} if table == "sys_user_has_role" else {}
        self._add(table, self.count, user=_id(user), **joined, **state, **values)

    def _article(
        self,
        title: str,
        text: str,
        readers: frozenset[str] | None = None,
        *,
        base: int = 21,
        **values: str,
    ) -> str:
        """Readers None: it must not get into Rudix."""
        self.count += 1
        fields = {
            "number": f"KB{self.count:07d}",
            "short_description": self.own(title),
            "text": f"<h2>{self.own(title)}</h2><p>{self.own(text)}</p>",
            "article_type": "text",
            "kb_knowledge_base": _id(base),
            "workflow_state": "published",
            "valid_to": "2100-01-01",
            "sys_domain": "global",
            **values,
        }
        item_id = self._add("kb_knowledge", self.count, **fields)
        if readers is not None:
            name = f"{fields['number']}: {fields['short_description']}"
            self.expected[item_id] = Expect(name, readers, (self.own(text),))
        return item_id

    def _incident(self, title: str, text: str, *, caller: int, **values: str) -> str:
        self.count += 1
        fields = {
            "number": f"INC{self.count:07d}",
            "short_description": self.own(title),
            "description": self.own(text),
            "comments": self.own("We are on it"),
            "state": "In Progress",
            "opened_at": "2026-12-01 08:00:00",
            "caller_id": _id(caller),
            "opened_by": _id(1),
            "sys_domain": "global",
            **values,
        }
        item_id = self._add("incident", self.count, **fields)
        # The caller, the opener, and the role an admin confirmed; an inactive person is left out.
        readers = {self.person("olga"), self.person("vera")}
        readers |= {self.person("gino")} if caller == 3 else set()
        name = f"{fields['number']}: {fields['short_description']}"
        texts = (self.own(text), self.own("We are on it"), "In Progress")
        self.expected[item_id] = Expect(name, frozenset(readers), texts)
        return item_id

    def _change(self, item_id: str, **values: str) -> dict[str, str]:
        table, _, sys_id = item_id.partition(":")
        row = next(row for row in self.tables[table] if row["sys_id"] == sys_id)
        row.update(values, sys_updated_on=self._time())
        return row

    def add_item(self, title: str, text: str) -> str:
        item_id = self._article("", "", base=22)
        row = self._change(item_id, short_description=title, text=f"<p>{text}</p>")
        name = f"{row['number']}: {title}"
        self.expected[item_id] = Expect(name, frozenset({self.person("gino")}), (text,))
        return item_id

    def new(self) -> None:
        super().new()
        self._incident("Phone", "No signal", caller=3)

    def edit(self) -> None:
        self._change(self.first, text=f"<p>{self.own('Book by bus')}</p>")
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, want.readers, (self.own("Book by bus"),))
        self._change(self.ticket, close_notes=self.own("Fire is out"), state="Resolved")
        want = self.expected[self.ticket]
        texts = (*want.text[:2], self.own("Fire is out"), "Resolved")
        self.expected[self.ticket] = Expect(want.title, want.readers, texts)

    def rename(self) -> None:
        for item_id in (self.first, self.ticket):
            row = self._change(item_id, short_description=self.own("Another name"))
            want = self.expected[item_id]
            name = f"{row['number']}: {self.own('Another name')}"
            self.expected[item_id] = Expect(name, want.readers, want.text)

    def move(self) -> None:
        """An article goes to a knowledge base with other readers."""
        self._change(self.first, kb_knowledge_base=_id(22))
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, frozenset({self.person("gino")}), want.text)

    def delete(self) -> None:
        """An article is retired, an article and an incident are deleted."""
        self._change(self.first, workflow_state="retired")
        for item_id in (self.second, self.ticket):
            table, _, sys_id = item_id.partition(":")
            rows = self.tables[table]
            rows.remove(next(row for row in rows if row["sys_id"] == sys_id))
            self.count += 1
            self._add("sys_audit_delete", self.count, tablename=table, documentkey=sys_id)
        for item_id in (self.first, self.second, self.ticket):
            del self.expected[item_id]

    def access_lost(self) -> None:
        """Vera leaves the group and loses the role."""
        for table in ("sys_user_grmember", "sys_user_has_role"):
            rows = self.tables[table]
            rows[:] = [row for row in rows if row["user"] != _id(2)]
        for item_id, want in self.expected.items():
            left = frozenset(want.readers) - {self.person("vera")}
            self.expected[item_id] = Expect(want.title, left, want.text)

    def add_sparse(self) -> None:
        article = self._article("", "", base=22, short_description="", valid_to="")
        self._change(article, text="")
        number = self._find_number(article)
        self.expected[article] = Expect(number, frozenset({self.person("gino")}), (number,))
        ticket = self._incident("Bare", "", caller=0, caller_id="", opened_by="", comments="")
        want = self.expected[ticket]
        self._change(ticket, state="", opened_at="", description="")
        self.expected[ticket] = Expect(
            want.title, frozenset({self.person("vera")}), (self.own("Bare"),)
        )

    def _find_number(self, item_id: str) -> str:
        table, _, sys_id = item_id.partition(":")
        return next(row["number"] for row in self.tables[table] if row["sys_id"] == sys_id)

    def add_odd(self) -> None:
        gino = frozenset({self.person("gino")})
        odd = self._article("Odd", "readable", gino, base=22)
        body = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self._change(odd, text=body)
        large = self._article("Large", "", gino, base=22)
        self._change(large, text="x" * _MOST)
        want = self.expected[large]
        self.expected[large] = Expect(want.title, want.readers)
        # A knowledge base nobody can read about: closed, never open.
        lost = self._article("Lost", "somewhere", frozenset(), base=29)
        self.expected[lost] = Expect(self.expected[lost].title, "unknown", self.expected[lost].text)

    # -- API ---------------------------------------------------------------------------

    def rate_limited(self, seconds: int) -> Answer:
        headers = {"retry-after": str(seconds), "x-ratelimit-limit": "100"}
        return Answer(429, headers=headers, json={"error": {"message": "Rate limit exceeded"}})

    def unauthorized(self) -> Answer:
        body = {"error": {"message": "User Not Authenticated", "detail": ""}, "status": "failure"}
        return Answer(401, json=body)

    def read(self, table: str, call: Call) -> Answer:
        known = {*_ROW, *_COLUMNS[table]}
        rows = list(self.tables[table])
        orders: list[tuple[str, bool]] = []
        for part in call.query["sysparm_query"].split("^"):
            if part.startswith("ORDERBY"):
                falling = part.startswith("ORDERBYDESC")
                name = part.removeprefix("ORDERBYDESC").removeprefix("ORDERBY")
                check(name in known, f"{table} has no column {name}")
                orders.append((name, falling))
            elif part:
                test = self._term(table, part, known)
                rows = [row for row in rows if test(row)]
        for name, falling in reversed(orders):
            rows.sort(key=lambda row, name=name: row[name], reverse=falling)  # type: ignore[misc]
        fields = call.query["sysparm_fields"].split(",")
        check(set(fields) <= known, f"{table} has no {sorted(set(fields) - known)}")
        limit = int(call.query["sysparm_limit"])
        check(1 <= limit <= 10000, "sysparm_limit is out of range")
        shown = call.query.get("sysparm_display_value", "false")
        check(shown in ("true", "false", "all"), "an unknown display value")
        # The limit and the count come before the access rules.
        visible = [row for row in rows[:limit] if row["sys_id"] not in self.hidden]
        result = [{name: self._value(row, name, shown) for name in fields} for row in visible]
        return Answer(200, json={"result": result}, headers={"x-total-count": str(len(rows))})

    @staticmethod
    def _value(row: dict[str, str], name: str, shown: str) -> Any:
        # A journal field has no stored value.
        stored = "" if name == "comments" else row[name]
        return {"value": stored, "display_value": row[name]} if shown == "all" else stored

    @staticmethod
    def _term(table: str, part: str, known: set[str]) -> Callable[[dict[str, str]], bool]:
        match = _TERM.fullmatch(part)
        check(match is not None, f"an unreadable query part {part}")
        assert match is not None
        name, operator, wanted = match.groups()
        check(name in known, f"{table} has no column {name}")
        if name.endswith("_on"):
            datetime.strptime(wanted, "%Y-%m-%d %H:%M:%S")
        if operator == "IN":
            return lambda row: row[name] in wanted.split(",")
        if operator == "=":
            return lambda row: row[name] == wanted
        return lambda row: row[name] > wanted or (operator == ">=" and row[name] == wanted)


SIMULATION = ServiceNow
