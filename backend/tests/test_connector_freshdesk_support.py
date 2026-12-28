"""A handwritten Freshdesk account for the connector tests."""

from __future__ import annotations

import base64
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.freshdesk.adapter import FreshdeskConnectorAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem

ORG = str(uuid4())
CONNECTION = str(uuid4())
API = "/api/v2"
KEY = "placeholder-key"


def credential(**settings: Any) -> dict[str, Any]:
    return {"service_account_json": {"subdomain": "acme", "api_key": KEY}, **settings}


def article(number: int, *, folder: int = 20, status: int = 2, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "title": f"Article {number}",
        "description": f"<p>Text {number}</p>",
        "status": status,
        "folder_id": folder,
        "category_id": 10,
        "updated_at": "2026-12-01T10:00:00Z",
        **extra,
    }


def folder(number: int, visibility: object = 1, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "visibility": visibility,
        "parent_folder_id": None,
        "category_id": 10,
        "sub_folders_count": 0,
        **extra,
    }


def ticket(number: int, *, updated: str = "2026-12-20T10:00:00Z", **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "subject": f"Ticket {number}",
        "description_text": f"Question {number}",
        "status": 4,
        "priority": 2,
        "type": "Question",
        "tags": ["b", "a"],
        "group_id": 50,
        "responder_id": 3,
        "spam": False,
        "deleted": False,
        "updated_at": updated,
        **extra,
    }


def agent(number: int, scope: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "type": "support_agent",
        "ticket_scope": scope,
        "contact": {"active": True, "email": f"a{number}@acme.example.test"},
        **extra,
    }


class FakeFreshdesk:
    def __init__(self) -> None:
        self.categories = [{"id": 10}]
        self.folders = {20: folder(20), 21: folder(21, 3)}
        self.articles = {1: article(1), 2: article(2, folder=21), 3: article(3, status=1)}
        self.tickets = {11: ticket(11), 12: ticket(12, group_id=None, responder_id=None)}
        self.conversations: dict[int, list[dict[str, Any]]] = {
            11: [
                {
                    "id": 1,
                    "body": "<p>Still broken</p>",
                    "incoming": True,
                    "private": False,
                    "created_at": "2026-12-20T09:00:00Z",
                },
                {
                    "id": 2,
                    "body_text": "Refund them",
                    "private": True,
                    "created_at": "2026-12-20T09:30:00Z",
                },
                {"id": 3, "body_text": "Sent", "private": False, "from_email": "x@y.test"},
            ]
        }
        self.agents = {1: agent(1, 1), 2: agent(2, 2), 3: agent(3, 3)}
        self.groups: dict[int, dict[str, Any]] = {50: {"id": 50, "agent_ids": [2]}}
        self.me = 1
        # path -> an answer in place of the real one
        self.fail: dict[str, httpx.Response | Exception] = {}
        self.requests: list[httpx.Request] = []

    def adapter(self) -> FreshdeskConnectorAdapter:
        return FreshdeskConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET"
        assert request.url.host == "acme.freshdesk.com"
        pair = base64.b64encode(f"{KEY}:X".encode()).decode()
        assert request.headers["authorization"] == f"Basic {pair}"
        path = request.url.path.removeprefix(API)
        if path in self.fail:
            answer = self.fail[path]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return self.route(path, dict(request.url.params))

    def route(self, path: str, query: dict[str, str]) -> httpx.Response:
        parts = path.strip("/").split("/")
        match parts:
            case ["solutions", "categories"]:
                return self.page(self.categories, query)
            case ["solutions", "categories", number]:
                return self.one({row["id"]: row for row in self.categories}, number)
            case ["solutions", "categories", _, "folders"]:
                return self.page(list(self.folders.values()), query)
            case ["solutions", "folders", number]:
                return self.one(self.folders, number)
            case ["solutions", "folders", number, "subfolders"]:
                rows = self.folders.values()
                return self.page([f for f in rows if f["parent_folder_id"] == int(number)], query)
            case ["solutions", "folders", number, "articles"]:
                rows = self.articles.values()
                return self.page([a for a in rows if a["folder_id"] == int(number)], query)
            case ["solutions", "articles", number]:
                return self.one(self.articles, number)
            case ["tickets"]:
                return self.page(self.listed(query), query)
            case ["tickets", number]:
                return self.one(self.tickets, number)
            case ["tickets", number, "conversations"]:
                if int(number) not in self.tickets:
                    return httpx.Response(404)
                return self.page(self.conversations.get(int(number), []), query)
            case ["agents", "me"]:
                return self.one(self.agents, str(self.me))
            case ["agents"]:
                return self.page(list(self.agents.values()), query)
            case ["agents", number]:
                return self.one(self.agents, number)
            case ["groups", number]:
                return self.one(self.groups, number)
        raise AssertionError(f"unknown path {path}")

    def listed(self, query: dict[str, str]) -> list[dict[str, Any]]:
        only = query.get("filter")
        rows = [
            t
            for t in self.tickets.values()
            if str(t["updated_at"]) > query["updated_since"]
            and (t[only] if only else not (t["deleted"] or t["spam"]))
        ]
        return sorted(rows, key=lambda row: str(row["updated_at"]))

    @staticmethod
    def one(rows: dict[int, dict[str, Any]], number: str) -> httpx.Response:
        found = rows.get(int(number))
        return httpx.Response(404) if found is None else httpx.Response(200, json=found)

    @staticmethod
    def page(rows: list[dict[str, Any]], query: dict[str, str]) -> httpx.Response:
        number, size = int(query["page"]), int(query["per_page"])
        shown = rows[(number - 1) * size : number * size]
        headers = {}
        if number * size < len(rows):
            # A hostile address: it must never be followed.
            headers["link"] = '<https://evil.example.test/steal>; rel="next"'
        return httpx.Response(200, json=shown, headers=headers)


def call(**extra: Any) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": credential(),
        "cursor": {},
        "page_size": 100,
        **extra,
    }


async def full(
    adapter: FreshdeskConnectorAdapter, secrets: dict[str, Any], page_size: int = 100
) -> tuple[dict[str, NormalizedExternalItem], dict[str, Any]]:
    cursor: dict[str, Any] = {}
    items: dict[str, NormalizedExternalItem] = {}
    for _ in range(200):
        page = await adapter.list_items(
            **call(decrypted_credential=secrets, cursor=cursor, page_size=page_size)
        )
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        assert page.next_cursor != cursor
        cursor = page.next_cursor or {}
    raise AssertionError("the full pass does not end")


async def delta(
    adapter: FreshdeskConnectorAdapter,
    secrets: dict[str, Any],
    cursor: dict[str, Any],
    page_size: int = 100,
) -> tuple[dict[str, NormalizedExternalItem], set[str], dict[str, Any], bool]:
    """Changed items, removed ids, the next cursor, and whether a full pass is wanted."""
    changed: dict[str, NormalizedExternalItem] = {}
    removed: set[str] = set()
    for _ in range(200):
        page = await adapter.delta_sync(
            **call(decrypted_credential=secrets, cursor=cursor, page_size=page_size)
        )
        for entry in page.items:
            if entry.is_deleted:
                removed.add(entry.provider_item_id)
            else:
                assert entry.item is not None
                changed[entry.provider_item_id] = entry.item
        cursor = page.next_cursor or cursor
        if not page.has_more:
            return changed, removed, cursor, page.full_pass_needed
    raise AssertionError("the delta does not end")
