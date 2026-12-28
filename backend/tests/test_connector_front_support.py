"""A small handwritten Front account served through ``httpx.MockTransport``."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.front.adapter import FrontConnectorAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem

ORG, CONNECTION = str(uuid4()), str(uuid4())
NOW = 4_000_000_000.0  # always inside the history window
BOTH = ["knowledge_base", "inb_sup"]


def credential(**settings: Any) -> dict[str, Any]:
    return {"access_token": "placeholder-token", "connection_scope": "c1", **settings}


def link(path: str) -> str:
    return f"https://acme.api.frontapp.com{path}"


def inbox(number: str, *, private: bool = False) -> dict[str, Any]:
    return {"id": number, "name": f"Name of {number}", "is_private": private}


def talk(number: str, **more: Any) -> dict[str, Any]:
    return {
        "id": number,
        "type": "conversation",
        "subject": "Broken cup",
        "status": "assigned",
        "is_private": False,
        "updated_at": NOW,
        "_links": {"related": {"last_message": link("/messages/msg_1")}},
        **more,
    }


def article(number: str, base: str = "knb_1", category: str | None = None, **more: Any) -> dict:
    return {
        "id": number,
        "name": f"Title {number}",
        "content": "<p>Nine to five</p>",
        "status": "published",
        "updated_at": NOW,
        "_links": {
            "related": {
                "knowledge_base": link(f"/knowledge_bases/{base}"),
                "category": category and link(f"/knowledge_base_categories/{category}"),
            }
        },
        **more,
    }


def mate(number: str, **more: Any) -> dict[str, Any]:
    email = f"{number}@example.test"
    return {"id": number, "email": email, "type": "user", "is_blocked": False, **more}


class FakeFront:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        # path -> (status, headers) or a whole answer, instead of the normal one.
        self.override: dict[str, Any] = {}
        self.bases = {
            "knb_1": {"type": "external", "status": "published"},
            "knb_2": {"type": "internal", "status": "published"},
        }
        self.categories = [{"id": "kbc_1", "is_hidden": False}]
        self.articles = {
            "kba_1": article("kba_1", category="kbc_1"),
            "kba_2": article("kba_2", "knb_2"),
        }
        self.inboxes = {"inb_sup": inbox("inb_sup"), "inb_me": inbox("inb_me", private=True)}
        self.conversations = {"cnv_1": talk("cnv_1")}
        self.membership = {"cnv_1": ["inb_sup"]}
        self.messages: list[dict[str, Any]] = [
            {
                "id": "msg_1",
                "created_at": 10,
                "is_inbound": True,
                "body": "<p>It leaks</p>",
                "draft_mode": None,
            },
            {"id": "msg_2", "created_at": 11, "body": "secret draft", "draft_mode": "private"},
            {"id": "msg_3", "created_at": 12, "type": "internal", "text": "team talk"},
        ]
        self.comments = [{"id": "com_1", "body": "between us", "posted_at": 13}]
        self.teammates = [mate("tea_1"), mate("tea_2", is_blocked=True), mate("tea_3", type="ai")]
        self.page_size = 100

    def adapter(self) -> FrontConnectorAdapter:
        return FrontConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET"
        assert request.url.host == "api2.frontapp.com"
        path = request.url.path
        if path in self.override:
            given = self.override[path]
            if isinstance(given, Exception):
                raise given
            if isinstance(given, tuple):
                return httpx.Response(given[0], headers=given[1], json={})
            return given if isinstance(given, httpx.Response) else httpx.Response(200, json=given)
        found = self.answer(path.strip("/").split("/"))
        if found is None:
            return httpx.Response(404, json={})
        if isinstance(found, list):
            start = int(request.url.params.get("page_token", "0"))
            end = start + min(self.page_size, int(request.url.params.get("limit", "100")))
            following = link(f"{path}?page_token={end}") if end < len(found) else None
            body = {"_results": found[start:end], "_pagination": {"next": following}}
            return httpx.Response(200, json=body)
        return httpx.Response(200, json=found)

    def answer(self, parts: list[str]) -> Any:
        match parts:
            case ["me"]:
                return {"id": "cmp_1"}
            case ["teammates"]:
                return self.teammates
            case ["knowledge_bases"]:
                return [{"id": key, **value} for key, value in self.bases.items()]
            case ["knowledge_bases", key, "content"]:
                return self.bases.get(key)
            case ["knowledge_bases", _, "categories"]:
                return self.categories
            case ["knowledge_bases", key, "articles"]:
                base = f"/knowledge_bases/{key}"
                return [
                    {k: v for k, v in row.items() if k not in ("name", "content", "status")}
                    for row in self.articles.values()
                    if str(row["_links"]["related"]["knowledge_base"]).endswith(base)
                ]
            case ["knowledge_base_articles", key, "content"]:
                return self.articles.get(key)
            case ["inboxes"]:
                return list(self.inboxes.values())
            case ["inboxes", key]:
                return self.inboxes.get(key)
            case ["inboxes", key, "teammates"]:
                return self.teammates
            case ["inboxes", key, "conversations"]:
                return [
                    row
                    for number, row in self.conversations.items()
                    if key in self.membership[number]
                ]
            case ["conversations", key]:
                return self.conversations.get(key)
            case ["conversations", key, "inboxes"]:
                return [self.inboxes[number] for number in self.membership[key]]
            case ["conversations", _, "messages"]:
                return self.messages
            case ["conversations", _, "comments"]:
                return self.comments
        return None


def arguments(cred: dict[str, Any], cursor: dict, **more: Any) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": cred,
        "cursor": cursor,
        "page_size": 2,
        **more,
    }


async def full(
    adapter: FrontConnectorAdapter, cred: dict[str, Any]
) -> tuple[dict[str, NormalizedExternalItem], dict]:
    items: dict[str, NormalizedExternalItem] = {}
    cursor: dict = {}
    for _ in range(30):
        page = await adapter.list_items(**arguments(cred, cursor))
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor
    raise AssertionError("the full pass does not end")


async def delta(
    adapter: FrontConnectorAdapter, cred: dict[str, Any], cursor: dict
) -> tuple[dict[str, NormalizedExternalItem], list[str], dict, bool]:
    """Changed items, removed ids, the next cursor, and whether a full pass is asked for."""
    items: dict[str, NormalizedExternalItem] = {}
    gone: list[str] = []
    for _ in range(30):
        page = await adapter.delta_sync(**arguments(cred, cursor))
        for change in page.items:
            if change.is_deleted:
                gone.append(change.provider_item_id)
            elif change.item:
                items[change.provider_item_id] = change.item
        cursor = page.next_cursor or {}
        if not page.has_more:
            return items, gone, cursor, page.full_pass_needed
    raise AssertionError("the delta does not end")
