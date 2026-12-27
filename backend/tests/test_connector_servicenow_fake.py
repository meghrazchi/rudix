"""An in-memory ServiceNow for the connector tests: Table API queries, access rules, counts."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs

import httpx

from app.domains.connectors.providers.servicenow.adapter import ServiceNowConnectorAdapter
from app.domains.connectors.services.provider_adapter import DeltaItem

ORG = "11111111-1111-1111-1111-111111111111"
CONNECTION = "22222222-2222-2222-2222-222222222222"
SOURCE = "33333333-3333-3333-3333-333333333333"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
OLD = "2026-11-01 10:00:00"
_PART = re.compile(r"([a-z_.]+)(>=|=|>|IN)(.*)")
_TIME = "%Y-%m-%d %H:%M:%S"
_MULTI = ("user", "group", "role", "company", "department", "location")


def sid(number: int) -> str:
    return f"{number:032x}"


class FakeServiceNow:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            name: []
            for name in (
                "kb_knowledge kb_knowledge_base kb_uc_can_read_mtom kb_uc_cannot_read_mtom "
                "user_criteria incident problem change_request sys_user sys_user_grmember "
                "sys_user_has_role sys_audit_delete"
            ).split()
        }
        self.hidden: set[str] = set()
        self.hidden_fields: set[str] = set()
        self.status: dict[str, int] = {}
        # Hours between the account's time zone and UTC.
        self.zone_hours = 0
        self.ignored_fields: set[str] = set()
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.before: Callable[[str, dict[str, str]], httpx.Response | None] = lambda *_: None

    def add(self, table: str, key: int, /, **values: str) -> dict[str, Any]:
        row = {"sys_id": sid(key), "sys_updated_on": OLD, "sys_created_on": OLD, **values}
        self.tables[table].append(row)
        return row

    def article(self, number: int, base: int = 1, **values: str) -> dict[str, Any]:
        defaults = {
            "number": f"KB{number}",
            "short_description": f"Article {number}",
            "text": f"<p>Body {number}</p>",
            "wiki": "",
            "article_type": "text",
            "kb_category": "",
            "kb_knowledge_base": sid(base),
            "workflow_state": "published",
            "valid_to": "2100-01-01",
            "can_read_user_criteria": "",
            "cannot_read_user_criteria": "",
            "roles": "",
        }
        return self.add("kb_knowledge", number, **{**defaults, **values})

    def ticket(self, number: int, table: str = "incident", **values: str) -> dict[str, Any]:
        defaults = {
            "number": f"INC{number}",
            "short_description": f"Ticket {number}",
            "description": f"Problem {number}",
            "opened_at": OLD,
            "caller_id": "",
            "opened_by": "",
        }
        return self.add(table, number, **{**defaults, **values})

    def base(self, number: int = 1, *, can: tuple[int, ...] = (), **values: str) -> None:
        self.add("kb_knowledge_base", number, title=f"Base {number}", active="true", **values)
        for index, criterion in enumerate(can):
            self.link("can", number * 1000 + index, number, criterion)

    def link(self, kind: str, number: int, base: int, criterion: int) -> dict[str, Any]:
        return self.add(
            f"kb_uc_{kind}_read_mtom",
            number,
            kb_knowledge_base=sid(base),
            user_criteria=sid(criterion),
        )

    def criterion(self, number: int, **values: str) -> dict[str, Any]:
        lists = dict.fromkeys(_MULTI, "")
        flags = {"active": "true", "advanced": "false", "match_all": "false"}
        return self.add("user_criteria", number, **{**lists, **flags, **values})

    def user(self, number: int, **values: str) -> None:
        email = f"user{number}@example.com"
        self.add("sys_user", number, **{"active": "true", "email": email, **values})

    def member(self, number: int, user: int, *, group: int = 0, role: str = "") -> None:
        person = next(row for row in self.tables["sys_user"] if row["sys_id"] == sid(user))
        values = {
            "user": sid(user),
            "user.active": person["active"],
            "user.email": person["email"],
        }
        if group:
            self.add("sys_user_grmember", number, group=sid(group), **values)
        else:
            extra = {"role": sid(900), "role.name": role}
            self.add("sys_user_has_role", number, **extra, **values)

    def _matches(self, row: dict[str, Any], part: str) -> bool:
        match = _PART.fullmatch(part)
        assert match is not None, part
        name, operator, wanted = match.groups()
        if name in self.ignored_fields:
            return True
        if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", wanted):
            shifted = datetime.strptime(wanted, _TIME) - timedelta(hours=self.zone_hours)
            wanted = shifted.strftime(_TIME)
        value = row.get(name, "")
        if operator == "IN":
            return value in wanted.split(",")
        return {"=": value == wanted, ">": value > wanted, ">=": value >= wanted}[operator]

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.host == "acme.service-now.com"
        assert request.headers["Authorization"] == "Bearer placeholder"
        table = request.url.path.removeprefix("/api/now/v2/table/")
        params = {key: value[0] for key, value in parse_qs(request.url.query.decode()).items()}
        self.requests.append((table, params))
        early = self.before(table, params)
        if early is not None:
            return early
        if table in self.status:
            return httpx.Response(self.status[table])
        rows = list(self.tables[table])
        parts = [part for part in params["sysparm_query"].split("^") if part]
        for part in parts:
            if not part.startswith("ORDERBY"):
                rows = [row for row in rows if self._matches(row, part)]
        for part in reversed(parts):
            if part.startswith("ORDERBY"):
                name = part.removeprefix("ORDERBYDESC").removeprefix("ORDERBY")
                if name not in self.ignored_fields:
                    rows.sort(key=lambda row, key=name: row.get(key, ""), reverse="DESC" in part)
        total = len(rows)
        page = rows[: int(params["sysparm_limit"])]
        shown = [self._shown(row, params) for row in page if row["sys_id"] not in self.hidden]
        headers = {
            "X-Total-Count": str(total),
            "Link": '<https://evil.example.com/steal>;rel="next"',
        }
        return httpx.Response(200, headers=headers, json={"result": shown})

    def _shown(self, row: dict[str, Any], params: dict[str, str]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name in params["sysparm_fields"].split(","):
            if name in row and name not in self.hidden_fields:
                value = row[name]
                if params["sysparm_display_value"] == "all":
                    stored = "" if name == "comments" else value
                    result[name] = {"value": stored, "display_value": value}
                else:
                    result[name] = value
        return result


def credential(**values: Any) -> dict[str, Any]:
    return {"access_token": "placeholder", "instance": "acme", **values}


def adapter_for(fake: FakeServiceNow, now: datetime = NOW) -> ServiceNowConnectorAdapter:
    transport = httpx.MockTransport(fake.handle)
    return ServiceNowConnectorAdapter(transport=transport, now=lambda: now)


def call_arguments(
    cursor: dict, page_size: int, source: str | None, config: dict
) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": SOURCE if source else None,
        "provider_source_id": source,
        "decrypted_credential": credential(**config),
        "cursor": json.loads(json.dumps(cursor)),
        "page_size": page_size,
    }


async def full(
    fake: FakeServiceNow,
    *,
    page_size: int = 2,
    source: str | None = None,
    now: datetime = NOW,
    between: Callable[[int], None] = lambda _: None,
    **config: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """All items by id, and the cursor the engine keeps: that of the last request."""
    adapter = adapter_for(fake, now)
    cursor: dict[str, Any] = {}
    items: dict[str, Any] = {}
    for count in range(60):
        page = await adapter.list_items(**call_arguments(cursor, page_size, source, config))
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            assert page.next_cursor is None
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor
        between(count)
    raise AssertionError("the full pass does not end")


async def delta(
    fake: FakeServiceNow,
    cursor: dict[str, Any],
    *,
    page_size: int = 2,
    now: datetime,
    **config: Any,
) -> tuple[dict[str, DeltaItem], dict[str, Any]]:
    adapter = adapter_for(fake, now)
    items: dict[str, DeltaItem] = {}
    for _ in range(60):
        page = await adapter.delta_sync(**call_arguments(cursor, page_size, None, config))
        items.update({item.provider_item_id: item for item in page.items})
        assert page.next_cursor is not None
        cursor = page.next_cursor
        if not page.has_more:
            return items, cursor
    raise AssertionError("the delta does not end")
