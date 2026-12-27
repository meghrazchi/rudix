"""A handwritten Freshservice account for the connector tests."""

from __future__ import annotations

import base64
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.freshservice.adapter import FreshserviceConnectorAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem

ORG = str(uuid4())
CONNECTION = str(uuid4())
KEY = "placeholder-key"
TICKETS = {"include_tickets": True}


def credential(**settings: Any) -> dict[str, Any]:
    return {
        "service_account_json": {"subdomain": "acme", "api_key": KEY},
        "connection_scope": "test-connection",
        "workspaces": ["2"],
        **settings,
    }


def workspace(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "name": f"Space {number}",
        "type": "workspace",
        "state": "active",
        "restricted": False,
        **extra,
    }


def category(number: int, **extra: Any) -> dict[str, Any]:
    return {"id": number, "workspace_id": 2, "visible_in_portals": [1], **extra}


def article(number: int, *, folder: int = 20, status: int = 2, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "title": f"Article {number}",
        "description": f"<p>Text {number}</p>",
        "status": status,
        "approval_status": None,
        "folder_id": folder,
        "workspace_id": 2,
        "updated_at": "2026-12-01T10:00:00Z",
        **extra,
    }


def folder(number: int, visibility: object = 1, **extra: Any) -> dict[str, Any]:
    return {"id": number, "visibility": visibility, "category_id": 10, "workspace_id": 2, **extra}


def ticket(number: int, *, updated: str = "2026-12-20T10:00:00Z", **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "subject": f"Ticket {number}",
        "description_text": f"Question {number}",
        "status": 4,
        "priority": 2,
        "type": "Incident",
        "responder_id": 2,
        "requester_id": 11,
        "workspace_id": 2,
        "spam": False,
        "deleted": False,
        "updated_at": updated,
        **extra,
    }


def agent(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "active": True,
        "email": f"a{number}@acme.example.test",
        "workspace_ids": [2],
        "member_of": [],
        **extra,
    }


def requester(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "active": True,
        "is_agent": False,
        "primary_email": f"r{number}@acme.example.test",
        "department_ids": [],
        **extra,
    }


class FakeFreshservice:
    def __init__(self) -> None:
        self.workspaces = [workspace(2), workspace(3)]
        self.categories: list[dict[str, Any]] = [category(10)]
        self.folders = {20: folder(20), 21: folder(21, 3)}
        # parent -> ids of the folders below it
        self.below: dict[int, list[dict[str, Any]]] = {}
        self.listed: list[int] | None = None
        self.articles = {1: article(1), 2: article(2, folder=21), 3: article(3, status=1)}
        self.tickets = {11: ticket(11)}
        self.conversations: dict[int, list[dict[str, Any]]] = {
            11: [
                {"id": 1, "body": "<p>Still broken</p>", "incoming": True, "private": False},
                {"id": 2, "body_text": "Refund them", "private": True},
                {"id": 3, "body_text": "Passed on", "private": False, "source": 6},
            ]
        }
        self.agents = {
            1: agent(1, workspace_ids=[2, 3], member_of=[50]),
            2: agent(2),
            3: agent(3, workspace_ids=[3], member_of=[50]),
        }
        self.requesters = {
            11: requester(11, department_ids=[40]),
            12: requester(12),
            13: requester(13, active=False, department_ids=[40]),
        }
        self.requester_groups: dict[int, list[int]] = {60: [12, 13]}
        # path -> an answer in place of the real one
        self.fail: dict[str, httpx.Response | Exception] = {}
        self.requests: list[httpx.Request] = []

    def adapter(self) -> FreshserviceConnectorAdapter:
        return FreshserviceConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET"
        assert request.url.host == "acme.freshservice.com"
        pair = base64.b64encode(f"{KEY}:X".encode()).decode()
        assert request.headers["authorization"] == f"Basic {pair}"
        path = request.url.path.removeprefix("/api/v2")
        if path in self.fail:
            answer = self.fail[path]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return self.route(path, dict(request.url.params))

    def route(self, path: str, query: dict[str, str]) -> httpx.Response:
        parts = path.strip("/").split("/")
        match parts:
            case ["workspaces"]:
                return self.page("workspaces", self.workspaces, query)
            case ["solutions", "categories"]:
                return self.page("categories", self.categories, query)
            case ["solutions", "categories", number]:
                rows = {row["id"]: row for row in self.categories}
                return self.one("category", rows, number)
            case ["solutions", "folders"]:
                listed = self.listed if self.listed is not None else list(self.folders)
                below = {row["id"] for rows in self.below.values() for row in rows}
                rows = [
                    self.folders[n]
                    for n in listed
                    if str(self.folders[n]["category_id"]) == query["category_id"]
                    and (self.listed is not None or n not in below)
                ]
                return self.page("folders", rows, query)
            case ["solutions", "folders", number]:
                return self.one("folder", self.folders, number)
            case ["solutions", "folders", number, "sub-folders"]:
                return httpx.Response(200, json={"sub_folders": self.below.get(int(number), [])})
            case ["solutions", "articles"]:
                wanted = int(query["folder_id"])
                rows = [a for a in self.articles.values() if a["folder_id"] == wanted]
                return self.page("articles", rows, query)
            case ["solutions", "articles", number]:
                return self.one("article", self.articles, number)
            case ["tickets"]:
                only = query.get("filter")
                rows = [
                    t
                    for t in self.tickets.values()
                    if t["updated_at"] > query["updated_since"]
                    and (t[only] if only else not (t["deleted"] or t["spam"]))
                ]
                return self.page("tickets", rows, query)
            case ["tickets", number]:
                return self.one("ticket", self.tickets, number)
            case ["tickets", number, "conversations"]:
                return self.page("conversations", self.conversations.get(int(number), []), query)
            case ["agents"]:
                return self.page("agents", list(self.agents.values()), query)
            case ["agents", number]:
                return self.one("agent", self.agents, number)
            case ["requesters"]:
                return self.page("requesters", list(self.requesters.values()), query)
            case ["requesters", number]:
                return self.one("requester", self.requesters, number)
            case ["requester_groups", number, "members"]:
                if int(number) not in self.requester_groups:
                    return httpx.Response(404, json={})
                members = [{"id": n} for n in self.requester_groups[int(number)]]
                return self.page("requesters", members, query)
        raise AssertionError(f"an unknown address: {path}")

    def one(self, key: str, rows: dict[int, dict[str, Any]], number: str) -> httpx.Response:
        if int(number) not in rows:
            return httpx.Response(404, json={})
        return httpx.Response(200, json={key: rows[int(number)]})

    def page(self, key: str, rows: list[Any], query: dict[str, str]) -> httpx.Response:
        page, size = int(query.get("page", "1")), int(query.get("per_page", "30"))
        start = (page - 1) * size
        headers = {}
        if start + size < len(rows):
            headers["link"] = '<https://evil.example.test/next>; rel="next"'
        return httpx.Response(200, json={key: rows[start : start + size]}, headers=headers)


async def full(
    adapter: FreshserviceConnectorAdapter, creds: dict[str, Any], *, page_size: int = 100
) -> tuple[dict[str, NormalizedExternalItem], dict[str, Any]]:
    items: dict[str, NormalizedExternalItem] = {}
    cursor: dict[str, Any] = {}
    for _ in range(200):
        page = await adapter.list_items(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=creds,
            cursor=cursor,
            page_size=page_size,
        )
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
        if cursor.get("phase") == "done":
            break
    return items, cursor


async def delta(
    adapter: FreshserviceConnectorAdapter,
    creds: dict[str, Any],
    cursor: dict[str, Any],
    *,
    page_size: int = 100,
) -> tuple[dict[str, NormalizedExternalItem], set[str], dict[str, Any], bool]:
    changed: dict[str, NormalizedExternalItem] = {}
    removed: set[str] = set()
    for _ in range(200):
        page = await adapter.delta_sync(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=creds,
            cursor=cursor,
            page_size=page_size,
        )
        for entry in page.items:
            if entry.is_deleted:
                removed.add(entry.provider_item_id)
            else:
                assert entry.item is not None
                changed[entry.provider_item_id] = entry.item
        cursor = page.next_cursor or {}
        if page.full_pass_needed or not page.has_more:
            return changed, removed, cursor, page.full_pass_needed
    raise AssertionError("the delta does not end")
