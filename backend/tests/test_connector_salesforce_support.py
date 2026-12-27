"""A small Salesforce org behind ``httpx.MockTransport``, for the Salesforce connector tests."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.domains.connectors.providers.salesforce.adapter import SalesforceConnectorAdapter

ORG = "11111111-1111-1111-1111-111111111111"
CONNECTION = "22222222-2222-2222-2222-222222222222"
HOST = "acme.my.salesforce.com"
Row = dict[str, Any]


def sid(prefix: str, number: int) -> str:
    return f"{prefix}{number:015d}"


ANN, BOB, CAT, DAN = (sid("005", n) for n in range(1, 5))
AGENT, EXTRA = sid("0PS", 1), sid("0PS", 2)


def stamp(days_ago: float = 0) -> str:
    moment = datetime.now(UTC) - timedelta(days=days_ago)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000+0000")


def field(name: str, kind: str = "string", **more: Any) -> Row:
    return {"name": name, "label": name, "type": kind, "permissionable": True, **more}


def case(number: int, days_ago: float = 1, **more: Any) -> Row:
    return {
        "Id": sid("500", number),
        "SystemModstamp": stamp(days_ago),
        "CaseNumber": f"{number:08d}",
        "Subject": f"Printer {number}",
        "Status": "New",
        **more,
    }


def article(number: int, days_ago: float = 1, language: str = "en_US", **more: Any) -> Row:
    return {
        "Id": sid("ka0", number),
        "KnowledgeArticleId": sid("kA0", number),
        "Language": language,
        "SystemModstamp": stamp(days_ago),
        "PublishStatus": "Online",
        "Title": f"Article {number}",
        "Answer__c": "<p>Turn it <b>off</b></p><p>and on</p>",
        "IsVisibleInApp": True,
        "DataCategorySelections": None,
        **more,
    }


class FakeOrg:
    """Answers the calls the connector makes; tests change its rows."""

    def __init__(self) -> None:
        self.describe: dict[str, Row] = {
            "Case": {
                "label": "Case",
                "fields": [
                    field("CaseNumber", permissionable=False),
                    field("Subject"),
                    field("Status", "picklist"),
                    field("Secret__c"),
                    field("Score__c", "double", calculated=True),
                    field("OwnerId", "reference"),
                ],
            },
            "Knowledge__kav": {
                "label": "Knowledge",
                "childRelationships": [
                    {"childSObject": "Vote", "relationshipName": "Votes"},
                    {
                        "childSObject": "Knowledge__DataCategorySelection",
                        "relationshipName": "DataCategorySelections",
                    },
                ],
                "fields": [
                    field("Title", permissionable=False),
                    field("Answer__c", "textarea", custom=True, htmlFormatted=True),
                    field("IsVisibleInApp", "boolean", permissionable=False),
                ],
            },
            "Knowledge__ka": {"label": "Article", "replicateable": True, "fields": []},
        }
        self.models = {"Case": "Read", "Knowledge__kav": "Edit"}
        self.assignments = [(ANN, AGENT), (BOB, AGENT)]
        self.object_permissions = [("Case", AGENT, False), ("Knowledge__kav", AGENT, False)]
        self.field_permissions = [
            ("Case.Subject", AGENT),
            ("Case.Status", AGENT),
            ("Knowledge__kav.Answer__c", AGENT),
        ]
        self.rows: dict[str, list[Row]] = {"Case": [], "Knowledge__kav": [], "Knowledge__ka": []}
        self.tables: dict[str, list[Row]] = {
            "User": [
                {"Id": user, "Email": f"{name}@example.com", "UserRoleId": None}
                for user, name in ((ANN, "ann"), (BOB, "bob"), (CAT, "cat"))
            ],
            "TwoFactorMethodsInfo": [{"UserId": ANN}, {"UserId": CAT}],
            "CaseShare": [],
            "Group": [],
            "GroupMember": [],
            "UserRole": [],
        }
        self.deleted: dict[str, list[str]] = {}
        self.earliest = stamp(20)
        self.covered: str | None = None
        self.usage = "api-usage=10/1000"
        self.override: Callable[[httpx.Request], httpx.Response | None] = lambda request: None
        self.requests: list[httpx.Request] = []
        self.queries: list[str] = []

    def adapter(self) -> SalesforceConnectorAdapter:
        return SalesforceConnectorAdapter(httpx.MockTransport(self.answer))

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        soql = request.url.params.get("q", "")
        if soql:
            self.queries.append(soql)
        changed = self.override(request)
        if changed is not None:
            return changed
        body = self._query(soql) if soql else self._resource(request)
        return httpx.Response(200, json=body, headers={"Sforce-Limit-Info": self.usage})

    def _resource(self, request: httpx.Request) -> Row:
        parts = request.url.path.removeprefix("/services/data/v64.0/sobjects").strip("/").split("/")
        if parts == [""]:
            names = [*self.describe, "Hidden__kav"]
            return {"sobjects": [{"name": n, "queryable": n != "Hidden__kav"} for n in names]}
        if parts[1] == "describe":
            return self.describe[parts[0]]
        return {
            "deletedRecords": [{"id": value} for value in self.deleted.get(parts[0], [])],
            "earliestDateAvailable": self.earliest,
            "latestDateCovered": self.covered or stamp(0),
        }

    def _query(self, soql: str) -> Row:
        table = re.sub(r"\(SELECT.*?\)", "", soql).split(" FROM ")[1].split(" ")[0]
        names = re.findall(r"'([^']+)'", soql)
        rows: list[Row]
        if table == "PermissionSetAssignment":
            rows = [
                {"AssigneeId": user, "PermissionSetId": sets, "ExpirationDate": None}
                if isinstance(sets, str)
                else {"AssigneeId": user, **sets}
                for user, sets in self.assignments
            ]
        elif table == "ObjectPermissions":
            rows = [
                {"SobjectType": name, "ParentId": sets, "PermissionsViewAllRecords": every}
                for name, sets, every in self.object_permissions
                if name in names
            ]
        elif table == "FieldPermissions":
            rows = [
                {"Field": name, "ParentId": sets}
                for name, sets in self.field_permissions
                if name in names
            ]
        elif table == "EntityDefinition":
            rows = [
                {"QualifiedApiName": name, "InternalSharingModel": model}
                for name, model in self.models.items()
                if name in names
            ]
        elif table in self.tables:
            rows = self._filtered(self.tables[table], soql)
        else:
            rows = self._records(self.rows[table], soql)
        return {"totalSize": len(rows), "done": True, "records": rows}

    @staticmethod
    def _filtered(rows: list[Row], soql: str) -> list[Row]:
        match = re.search(r"(\w+) IN \(([^)]*)\)", soql)
        if match is None:
            return rows
        wanted = set(re.findall(r"'([^']+)'", match[2]))
        return [row for row in rows if row[match[1]] in wanted]

    @classmethod
    def _records(cls, rows: list[Row], soql: str) -> list[Row]:
        found = cls._filtered(rows, soql)
        if "PublishStatus = 'Online'" in soql:
            found = [row for row in found if row["PublishStatus"] == "Online"]
        for name in ("Id", "KnowledgeArticleId", "Language"):
            if match := re.search(rf"\b{name} = '([^']+)'", soql):
                found = [row for row in found if row[name] == match[1]]
        if match := re.search(r"SystemModstamp >= (\S+)", soql):
            since = datetime.fromisoformat(match[1])
            found = [row for row in found if datetime.fromisoformat(row["SystemModstamp"]) >= since]
        if match := re.search(r"Id > '([^']+)'", soql):
            found = [row for row in found if row["Id"] > match[1]]
        found = sorted(found, key=lambda row: row["Id"])
        limit = re.search(r"LIMIT (\d+)", soql)
        return found[: int(limit[1])] if limit else found


def credential(**more: Any) -> Row:
    return {
        "access_token": "placeholder-token",
        "instance_url": f"https://{HOST}",
        "connection_scope": f"{ORG}:{CONNECTION}",
        "objects": ["case"],
        **more,
    }


def call(cursor: Row, secret: Row, page_size: int = 2) -> Row:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": secret,
        # As stored: the cursor makes a round trip through JSON on every page.
        "cursor": json.loads(json.dumps(cursor)),
        "page_size": page_size,
    }


async def full_pass(adapter: SalesforceConnectorAdapter, secret: Row) -> tuple[list[Any], Row]:
    """All items, and the cursor the engine keeps: the one of the last page request."""
    items: list[Any] = []
    cursor: Row = {}
    while True:
        page = await adapter.list_items(**call(cursor, secret))
        items += page.items
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor


async def delta_pass(
    adapter: SalesforceConnectorAdapter, secret: Row, cursor: Row
) -> tuple[list[Any], Row]:
    items: list[Any] = []
    while True:
        page = await adapter.delta_sync(**call(cursor, secret))
        items += page.items
        if page.full_pass_needed:
            return items, {}
        assert page.next_cursor is not None
        cursor = page.next_cursor
        if not page.has_more:
            return items, cursor
