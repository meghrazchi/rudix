"""A Salesforce org with articles, private cases, and open accounts."""
# ruff: noqa: RUF012

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.connector_simulation.oauth import Revoke, SignIn
from tests.connector_simulation.service import UNKNOWN, Arrives, Expect, Service
from tests.connector_simulation.wire import Answer, Call, check, route

_GUIDE = "https://developer.salesforce.com/docs/platform/api-rest/guide"
_API = "/services/data/v64.0"
# Rows of one answer; Salesforce sends at most 2000 and may send fewer.
_BATCH = 2
_CONDITION = re.compile(r"([\w.]+) (=|>=|>|IN) (\(.*\)|'[^']*'|\S+)")
_QUERY = re.compile(
    r"SELECT (?P<columns>.+?) FROM (?P<table>\w+)(?: WHERE (?P<where>.+?))?"
    r"(?: ORDER BY Id LIMIT (?P<limit>\d+))?"
)
_SUBQUERY = "(SELECT DataCategoryName FROM DataCategorySelections)"
_FIELDS: dict[str, dict[str, dict[str, Any]]] = {
    "Case": {
        "CaseNumber": {"permissionable": False},
        "Subject": {},
        "Status": {"type": "picklist"},
        "Description": {"type": "textarea"},
        "Secret__c": {},
        "OwnerId": {"type": "reference"},
    },
    "Account": {"Name": {"permissionable": False}, "Industry": {"type": "picklist"}},
    "Knowledge__kav": {
        "Title": {"permissionable": False},
        "Answer__c": {"type": "textarea", "custom": True, "htmlFormatted": True},
        "IsVisibleInApp": {"type": "boolean", "permissionable": False},
    },
    "Knowledge__ka": {},
}
_RECORD = ("Id", "SystemModstamp")
_TABLES: dict[str, tuple[str, ...]] = {
    **{name: (*_RECORD, *fields) for name, fields in _FIELDS.items()},
    "Knowledge__kav": (
        *(*_RECORD, *_FIELDS["Knowledge__kav"], "KnowledgeArticleId", "Language"),
        *("PublishStatus", "DataCategorySelections"),
    ),
    "PermissionSetAssignment": (
        *("AssigneeId", "PermissionSetId", "ExpirationDate", "IsActive", "IsRevoked"),
        *("Assignee.IsActive", "Assignee.UserType", "PermissionSet.HasActivationRequired"),
    ),
    "ObjectPermissions": (
        *("ParentId", "SobjectType", "PermissionsRead", "PermissionsViewAllRecords"),
    ),
    "FieldPermissions": ("ParentId", "Field", "SobjectType", "PermissionsRead"),
    "EntityDefinition": ("QualifiedApiName", "InternalSharingModel"),
    "CaseShare": ("CaseId", "UserOrGroupId", "CaseAccessLevel"),
    "Group": ("Id", "Type", "RelatedId"),
    "GroupMember": ("GroupId", "UserOrGroupId"),
    "UserRole": ("Id", "ParentRoleId"),
    "User": ("Id", "Email", "UserRoleId", "IsActive", "UserType"),
    "TwoFactorMethodsInfo": ("UserId", "HasUserVerifiedEmailAddress"),
}


def _id(prefix: str, number: int) -> str:
    return f"{prefix}{number:015d}"


ANN, OLGA, VERA, GINO = (_id("005", number) for number in range(1, 5))
ADMIN, AGENT, SALES = (_id("0PS", number) for number in range(1, 4))
TEAM, LEADS = _id("00G", 1), _id("00G", 2)
_LEAD_ROLE = _id("00E", 1)


class Salesforce(Service):
    key = "salesforce"
    docs = (
        f"{_GUIDE}/resources-query-more-results.html",
        f"{_GUIDE}/resources-getdeleted.html",
        f"{_GUIDE}/headers-api-usage.html",
        "https://developer.salesforce.com/docs/platform/api-tooling/references/"
        "tooling-objects/tooling-entitydefinition.html",
        "https://developer.salesforce.com/docs/atlas.en-us.object_reference.meta/"
        "object_reference/sforce_api_objects_twofactormethodsinfo.htm",
    )
    page_size = 3
    pages = 7
    main_route = "query_Case"
    # The daily allowance is a rolling day without a time in the answer.
    long_wait = 3600
    arrives = {
        "edit": Arrives.next,
        "new": Arrives.next,
        "rename": Arrives.next,
        "move": Arrives.next,
        "delete": Arrives.next,
        "access_lost": Arrives.next,
    }
    unsupported = {
        "short_limit": "Salesforce has a daily allowance only; the run is put off for an hour",
        "repeated_item": "each answer names its number of rows; one with other rows is refused",
    }

    def __init__(self, name: str) -> None:
        # Every customer has a host of its own.
        site = f"https://{name}.my.salesforce.com"
        self.connect = {"my_domain": name}
        self.api_hosts = frozenset({f"{name}.my.salesforce.com"})
        self.sign_in = SignIn(
            docs=(
                "https://help.salesforce.com/s/articleView"
                "?id=xcloud.remoteaccess_oauth_web_server_flow.htm&type=5",
            ),
            authorize_url=f"{site}/services/oauth2/authorize",
            token_url=f"{site}/services/oauth2/token",
            scopes=("api", "refresh_token"),
            authorize_extra={"prompt": "login"},
            pkce=True,
            omits_refresh=True,
            # The lifetime is a session setting of the org and not in the answer.
            expires_in=None,
            revoke=Revoke("POST", f"{site}/services/oauth2/revoke", "form"),
            answer=lambda: {
                "scope": "refresh_token api",
                "instance_url": site,
                "id": f"https://login.salesforce.com/id/{_id('00D', 1)}/{ANN}",
                "issued_at": "1798000000000",
                "signature": "simulated",
            },
            keeps={"instance_url": site},
        )
        super().__init__(name)

    def seed(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {name: [] for name in _TABLES}
        self.deleted: dict[str, list[tuple[str, datetime]]] = {}
        self.locators: dict[str, tuple[str, str]] = {}
        self.count = 0
        self.seeded = False
        for user, name, role in (
            *((ANN, "ann", None), (OLGA, "olga", None)),
            *((VERA, "vera", _LEAD_ROLE), (GINO, "gino", None)),
        ):
            active = {"IsActive": True, "UserType": "Standard"}
            self._add("User", Id=user, Email=self.person(name), UserRoleId=role, **active)
            self._add("TwoFactorMethodsInfo", UserId=user, HasUserVerifiedEmailAddress=True)
        self._add("UserRole", Id=_LEAD_ROLE, ParentRoleId=None)
        for user, sets in ((ANN, ADMIN), (OLGA, AGENT), (VERA, AGENT), (GINO, SALES)):
            self._add(
                "PermissionSetAssignment",
                AssigneeId=user,
                PermissionSetId=sets,
                ExpirationDate=None,
                IsActive=True,
                IsRevoked=False,
                **{"Assignee.IsActive": True, "Assignee.UserType": "Standard"},
                **{"PermissionSet.HasActivationRequired": False},
            )
        readers = {"Case": AGENT, "Knowledge__kav": AGENT, "Account": SALES}
        for name, group in readers.items():
            model = "Private" if name == "Case" else "Read"
            self._add("EntityDefinition", QualifiedApiName=name, InternalSharingModel=model)
            for sets in (ADMIN, group):
                self._add(
                    "ObjectPermissions",
                    ParentId=sets,
                    SobjectType=name,
                    PermissionsRead=True,
                    PermissionsViewAllRecords=sets == ADMIN,
                )
                for field in _FIELDS[name]:
                    # Not everybody may read the secret, so nobody finds it.
                    if field != "Secret__c" or sets == ADMIN:
                        self._add(
                            "FieldPermissions",
                            ParentId=sets,
                            Field=f"{name}.{field}",
                            SobjectType=name,
                            PermissionsRead=True,
                        )
        self._add("Group", Id=TEAM, Type="Regular", RelatedId=None)
        self._add("GroupMember", GroupId=TEAM, UserOrGroupId=OLGA)
        self._add("Group", Id=LEADS, Type="Role", RelatedId=_LEAD_ROLE)
        self.article = self._article("Returns", "Send it back in 30 days")
        self.second_article = self._article("Warranty", "Two years")
        self.first = self._case("Broken cup", "It leaks", TEAM)
        self.second = self._case("Wrong colour", "Blue, not red", LEADS)
        self._case("Late parcel", "Where is it?", OLGA)
        self._case("Old", "of last year", OLGA, days=500)
        self._account("Tea House")
        self.seeded = True

    # -- data ------------------------------------------------------------------------

    def _time(self) -> str:
        moment = self.tick() if self.seeded else self.early()
        return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000+0000")

    def _add(self, table: str, /, **values: Any) -> dict[str, Any]:
        assert set(values) == set(_TABLES[table]), table
        self.tables[table].append(values)
        return values

    def _people(self, *names: str) -> frozenset[str]:
        return frozenset(self.person(name) for name in names)

    def _article(self, title: str, text: str, **values: Any) -> str:
        self.count += 1
        article_id = _id("kA0", self.count)
        now = self._time()
        self._add("Knowledge__ka", Id=article_id, SystemModstamp=now)
        row = {
            "Id": _id("ka0", self.count),
            "SystemModstamp": now,
            "Title": self.own(title),
            "Answer__c": f"<p>{self.own(text)}</p>",
            "IsVisibleInApp": True,
            "KnowledgeArticleId": article_id,
            "Language": "en_US",
            "PublishStatus": "Online",
            "DataCategorySelections": None,
        }
        self._add("Knowledge__kav", **{**row, **values})
        item_id = f"Knowledge__kav:{article_id}:en_US"
        self.expected[item_id] = Expect(
            self.own(title), self._people("ann", "olga", "vera"), (self.own(text),)
        )
        return item_id

    def _case(self, title: str, text: str, owner: str, *, days: int = 0, **values: Any) -> str:
        self.count += 1
        case_id, number = _id("500", self.count), f"{self.count:08d}"
        now = self._time()
        if days:
            old = datetime.now(UTC) - timedelta(days=days)
            now = old.strftime("%Y-%m-%dT%H:%M:%S.000+0000")
        row = {
            "Id": case_id,
            "SystemModstamp": now,
            "CaseNumber": number,
            "Subject": self.own(title),
            "Status": "New",
            "Description": self.own(text),
            "Secret__c": "only for admins",
            "OwnerId": owner,
        }
        self._add("Case", **{**row, **values})
        self._add("CaseShare", CaseId=case_id, UserOrGroupId=owner, CaseAccessLevel="All")
        if not days:
            readers = self._people("ann", "vera" if owner in (LEADS, VERA) else "olga")
            self.expected[f"Case:{case_id}"] = Expect(
                f"Case {number}: {self.own(title)}", readers, (self.own(text), "New")
            )
        return f"Case:{case_id}"

    def _account(self, name: str) -> str:
        self.count += 1
        account_id = _id("001", self.count)
        values = {"Name": self.own(name), "Industry": "Food"}
        self._add("Account", Id=account_id, SystemModstamp=self._time(), **values)
        readers = self._people("ann", "gino")
        self.expected[f"Account:{account_id}"] = Expect(self.own(name), readers, ("Food",))
        return f"Account:{account_id}"

    def _change(self, item_id: str, **values: Any) -> dict[str, Any]:
        table, _, rest = item_id.partition(":")
        column = "KnowledgeArticleId" if table == "Knowledge__kav" else "Id"
        record_id = rest.partition(":")[0]
        row = next(row for row in self.tables[table] if row[column] == record_id)
        now = self._time()
        row.update(values, SystemModstamp=now)
        if table == "Knowledge__kav":
            # Each published version is a record of its own under the same article.
            self.count += 1
            row["Id"] = _id("ka0", self.count)
            for parent in self.tables["Knowledge__ka"]:
                if parent["Id"] == record_id:
                    parent["SystemModstamp"] = now
        return row

    def add_item(self, title: str, text: str) -> str:
        item_id = self._article("", "")
        self._change(item_id, Title=title, Answer__c=f"<p>{text}</p>")
        name = " ".join(title.split())
        self.expected[item_id] = Expect(name, self._people("ann", "olga", "vera"), (text,))
        return item_id

    def new(self) -> None:
        super().new()
        self._case("New trouble", "just arrived", OLGA)
        self._account("Coffee House")

    def edit(self) -> None:
        self._change(self.article, Answer__c=f"<p>{self.own('Now 60 days')}</p>")
        self._change(self.first, Status="Closed", Description=self.own("Repaired"))
        for item_id, texts in (
            (self.article, (self.own("Now 60 days"),)),
            (self.first, (self.own("Repaired"), "Closed")),
        ):
            want = self.expected[item_id]
            self.expected[item_id] = Expect(want.title, want.readers, texts)

    def rename(self) -> None:
        name = self.own("Another name")
        self._change(self.article, Title=name)
        number = self._change(self.first, Subject=name)["CaseNumber"]
        for item_id, title in ((self.article, name), (self.first, f"Case {number}: {name}")):
            want = self.expected[item_id]
            self.expected[item_id] = Expect(title, want.readers, want.text)

    def move(self) -> None:
        """A case gets another owner; Salesforce writes its share rows again."""
        case_id = self._change(self.first, OwnerId=VERA)["Id"]
        for share in self.tables["CaseShare"]:
            if share["CaseId"] == case_id:
                share["UserOrGroupId"] = VERA
        want = self.expected[self.first]
        self.expected[self.first] = Expect(want.title, self._people("ann", "vera"), want.text)

    def delete(self) -> None:
        """A case and an article are deleted, another article is archived."""
        self._change(self.article, PublishStatus="Archived")
        for item_id, table in ((self.first, "Case"), (self.second_article, "Knowledge__ka")):
            record_id = item_id.split(":")[1]
            rows = self.tables[table]
            rows.remove(next(row for row in rows if row["Id"] == record_id))
            self.deleted.setdefault(table, []).append((record_id, self.tick()))
        versions = self.tables["Knowledge__kav"]
        gone = self.second_article.split(":")[1]
        versions[:] = [row for row in versions if row["KnowledgeArticleId"] != gone]
        for item_id in (self.article, self.first, self.second_article):
            del self.expected[item_id]

    def access_lost(self) -> None:
        """Vera loses her permission set."""
        rows = self.tables["PermissionSetAssignment"]
        rows[:] = [row for row in rows if row["AssigneeId"] != VERA]
        for item_id, want in self.expected.items():
            left = frozenset(want.readers) - {self.person("vera")}
            self.expected[item_id] = Expect(want.title, left, want.text)

    def add_sparse(self) -> None:
        case_id = self._case("", "", OLGA, Subject=None, Status=None, Description=None)
        number = self._change(case_id)["CaseNumber"]
        self.expected[case_id] = Expect(f"Case {number}", self._people("ann", "olga"), (number,))

    def add_odd(self) -> None:
        odd = self._article("Odd", "readable")
        body = f"<p>{self.own('readable')}<script>bad()</script></b><table><tr><td>&nbsp;"
        self._change(odd, Answer__c=body)
        categories = {"totalSize": 1, "done": True, "records": [{"DataCategoryName": "Tea"}]}
        for title, values in (
            ("Only for some", {"DataCategorySelections": categories}),
            ("Not in the app", {"IsVisibleInApp": False}),
        ):
            closed = self._article(title, "closed", **values)
            want = self.expected[closed]
            self.expected[closed] = Expect(want.title, UNKNOWN, want.text)

    # -- API ---------------------------------------------------------------------------

    @staticmethod
    def _error(status: int, code: str) -> Answer:
        return Answer(status, json=[{"message": "simulated", "errorCode": code}])

    def rate_limited(self, seconds: int) -> Answer:
        return self._error(403, "REQUEST_LIMIT_EXCEEDED")

    def unauthorized(self) -> Answer:
        return self._error(401, "INVALID_SESSION_ID")

    def route_name(self, call: Call) -> str:
        """Queries of different objects count as different calls."""
        name = super().route_name(call)
        found = re.search(r" FROM (\w+)", call.query.get("q", "").replace(_SUBQUERY, ""))
        return f"query_{found[1]}" if name == "query" and found else name

    def _reply(self, body: Any) -> Answer:
        return Answer(200, json=body, headers={"sforce-limit-info": "api-usage=18/100000"})

    @route("GET", f"{_API}/sobjects")
    def _objects(self, call: Call) -> Answer:
        names = [{"name": name, "queryable": True} for name in _FIELDS]
        return self._reply({"encoding": "UTF-8", "maxBatchSize": 200, "sobjects": names})

    @route("GET", f"{_API}/sobjects/{{name}}/describe")
    def _describe(self, call: Call, name: str) -> Answer:
        if name not in _FIELDS:
            return self._error(404, "NOT_FOUND")
        standard = {"type": "string", "permissionable": True, "custom": False, "calculated": False}
        fields = [
            {**standard, "name": field, "label": field.removesuffix("__c"), **more}
            for field, more in _FIELDS[name].items()
        ]
        relations = [
            {"childSObject": "Vote", "relationshipName": "Votes"},
            {
                "childSObject": "Knowledge__DataCategorySelection",
                "relationshipName": "DataCategorySelections",
            },
        ]
        return self._reply(
            {
                "name": name,
                "label": name.partition("__")[0],
                "replicateable": True,
                "fields": fields,
                "childRelationships": relations if name == "Knowledge__kav" else [],
            }
        )

    @route("GET", f"{_API}/sobjects/{{name}}/deleted/", query=("start", "end"))
    def _deleted(self, call: Call, name: str) -> Answer:
        check(name in _FIELDS, f"an unknown object {name}")
        start, end = (datetime.fromisoformat(call.query[key]) for key in ("start", "end"))
        check(start.tzinfo is not None and end.tzinfo is not None, "a time without a zone")
        check(end - start > timedelta(minutes=1), "the period is too short")
        now = datetime.now(UTC)
        check(start > now - timedelta(days=15), "deletions are kept for 15 days")
        rows = [
            {"id": record_id, "deletedDate": when.isoformat()}
            for record_id, when in self.deleted.get(name, [])
        ]
        return self._reply(
            {
                "deletedRecords": rows,
                "earliestDateAvailable": (now - timedelta(days=15)).isoformat(),
                "latestDateCovered": end.isoformat(),
            }
        )

    @route("GET", f"{_API}/query", query=("q",))
    def _query(self, call: Call) -> Answer:
        soql = call.query["q"]
        parts = _QUERY.fullmatch(soql.replace(_SUBQUERY, "DataCategorySelections"))
        check(parts is not None and parts["table"] in _TABLES, f"an unreadable query {soql}")
        assert parts is not None
        known = _TABLES[parts["table"]]
        columns = parts["columns"].split(", ")
        check(set(columns) <= set(known), f"unknown fields {sorted(set(columns) - set(known))}")
        rows = self.tables[parts["table"]]
        for part in (parts["where"] or "").split(" AND "):
            if part:
                test = self._condition(part, known)
                rows = [row for row in rows if test(row)]
        if parts["limit"]:
            rows = sorted(rows, key=lambda row: row["Id"])[: int(parts["limit"])]
        shown = [{name: row[name] for name in columns} for row in rows]
        listing = f"{soql} at {len(self.calls)}"
        self.calls[listing] = shown
        return self._batch(listing, None, main=parts["table"] == "Case")

    @property
    def calls(self) -> dict[str, list[dict[str, Any]]]:
        """Results of earlier queries, for their next batches."""
        return self.__dict__.setdefault("_results", {})

    def _batch(self, listing: str, token: str | None, *, main: bool) -> Answer:
        rows = self.calls[listing]
        page, following = self.paging.cut(listing, rows, limit=_BATCH, token=token, main=main)
        body: dict[str, Any] = {"totalSize": len(rows), "done": following is None, "records": page}
        if following:
            number = int(following.rpartition(".")[2].strip("="))
            locator = f"{_id('01g', number)}-{_BATCH}"
            self.locators[locator] = (listing, following)
            body["nextRecordsUrl"] = f"{_API}/query/{locator}"
        return self._reply(body)

    @route("GET", f"{_API}/query/{{locator}}")
    def _more(self, call: Call, locator: str) -> Answer:
        check(locator in self.locators, "a paging address nobody handed out")
        listing, token = self.locators[locator]
        return self._batch(listing, token, main=" FROM Case " in listing)

    @staticmethod
    def _condition(part: str, known: tuple[str, ...]) -> Callable[[dict[str, Any]], bool]:
        match = _CONDITION.fullmatch(part)
        check(match is not None, f"an unreadable condition {part}")
        assert match is not None
        name, operator, text = match.groups()
        check(name in known, f"an unknown field {name}")
        if operator == "IN":
            wanted = re.findall(r"'([^']*)'", text)
            return lambda row: row[name] in wanted
        if name == "SystemModstamp":
            check(operator == ">=" and "'" not in text, "a time is written without quotes")
            since = datetime.fromisoformat(text)
            check(since.tzinfo is not None, "a time without a zone")
            return lambda row: datetime.fromisoformat(row[name]) >= since
        value: Any = {"true": True, "false": False}.get(text, text.strip("'"))
        if operator == "=":
            return lambda row: row[name] == value
        return lambda row: row[name] > value


SIMULATION = Salesforce
