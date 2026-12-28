"""A small fake of one team, served through ``httpx.MockTransport``. No real values."""

from __future__ import annotations

from typing import Any

import httpx

from app.domains.connectors.providers.stack_overflow.adapter import StackOverflowConnectorAdapter

ORG = "00000000-0000-0000-0000-000000000001"
CONNECTION = "00000000-0000-0000-0000-000000000002"
TOKEN = "placeholder-token-value"
ADDRESS = "https://stackoverflowteams.com/c/acme"
SIZE = 2


def credential(address: str = ADDRESS, scope: str = "one", **extra: Any) -> dict[str, Any]:
    return {
        "service_account_json": {"address": address, "token": TOKEN},
        "connection_scope": scope,
        **extra,
    }


def post(number: int, title: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "title": title,
        "body": f"<p>{title} body</p>",
        "tags": [{"name": "ops"}],
        "owner": {"name": "Vera"},
        "creationDate": "2026-01-02T03:04:05Z",
        "score": 2,
        "commentCount": 0,
        **extra,
    }


def answer(number: int, text: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "body": f"<p>{text}</p>",
        "score": 1,
        "isAccepted": False,
        "commentCount": 0,
        "owner": {"name": "Olga"},
        "creationDate": "2026-01-03T00:00:00Z",
        **extra,
    }


class FakeStack:
    def __init__(self) -> None:
        self.users = [
            {"id": 1, "email": "admin@example.test"},
            {"id": 2, "email": "vera@example.test"},
            {"id": 3},
        ]
        self.questions = [post(1, "First"), post(2, "Second"), post(3, "Third")]
        self.answers: dict[int, list[dict[str, Any]]] = {1: [answer(11, "Yes")]}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.articles = [post(5, "Guide", state="published", type="policy")]
        self.collections = [
            post(
                7,
                "Shelf",
                description="For newcomers",
                content=[{"type": "article", "title": "Guide"}, {"type": "question", "title": "Q"}],
            )
        ]
        self.requests: list[httpx.Request] = []
        # Path suffix -> (status, headers, body) instead of the real answer.
        self.faults: dict[str, tuple[int, dict[str, str], Any]] = {}
        self.headers: dict[str, str] = {}
        self.page_size = SIZE

    def adapter(self) -> StackOverflowConnectorAdapter:
        return StackOverflowConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        for prefix in ("/v3/teams/acme", "/api/v3/teams/inner", "/api/v3"):
            if path.startswith(prefix):
                path = path[len(prefix) :]
                break
        if path in self.faults:
            status, headers, body = self.faults[path]
            if isinstance(body, bytes):
                return httpx.Response(status, headers=headers, content=body)
            return httpx.Response(status, headers=headers, json=body)
        return self.route(path, int(request.url.params.get("page", "1")))

    def route(self, path: str, page: int) -> httpx.Response:
        parts = path.strip("/").split("/")
        lists = {
            "questions": self.questions,
            "articles": self.articles,
            "collections": self.collections,
            "users": self.users,
        }
        if parts == ["users", "me"]:
            return self.json(self.users[0])
        if len(parts) == 1:
            return self.page(lists[parts[0]], page)
        if parts[-1] == "comments":
            return self.json(self.comments.get("/".join(parts[:-1]), []))
        if parts[-1] == "answers":
            return self.page(self.answers.get(int(parts[1]), []), page)
        found = [row for row in lists[parts[0]] if row["id"] == int(parts[1])]
        return self.json(found[0]) if found else httpx.Response(404, json={})

    def json(self, body: Any) -> httpx.Response:
        return httpx.Response(200, json=body, headers=self.headers)

    def page(self, rows: list[Any], number: int) -> httpx.Response:
        start = (number - 1) * self.page_size
        total = -(-len(rows) // self.page_size)
        return self.json({"items": rows[start : start + self.page_size], "totalPages": total})


def arguments(given: dict[str, Any], cursor: dict[str, Any], size: int = 10) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": given,
        "cursor": cursor,
        "page_size": size,
    }


async def full(
    adapter: StackOverflowConnectorAdapter, given: dict[str, Any], size: int = 10
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Every item of a full pass, and the cursor of its last request."""
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    for _ in range(50):
        page = await adapter.list_items(**arguments(given, cursor, size))
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        cursor = page.next_cursor or {}
    raise AssertionError("the full pass does not end")


async def delta(
    adapter: StackOverflowConnectorAdapter,
    given: dict[str, Any],
    cursor: dict[str, Any],
    size: int = 10,
) -> tuple[dict[str, Any], list[str], dict[str, Any], bool]:
    """Changed items, removed ids, the next cursor and whether a full pass is asked for."""
    items: dict[str, Any] = {}
    removed: list[str] = []
    for _ in range(50):
        page = await adapter.delta_sync(**arguments(given, cursor, size))
        items.update({c.provider_item_id: c.item for c in page.items if not c.is_deleted})
        removed += [c.provider_item_id for c in page.items if c.is_deleted]
        if not page.has_more:
            return items, removed, page.next_cursor or {}, page.full_pass_needed
        cursor = page.next_cursor or {}
    raise AssertionError("the delta does not end")


async def text_of(adapter: StackOverflowConnectorAdapter, item: Any, given: dict[str, Any]) -> str:
    found = await adapter.download_file_content(
        provider_item_id=item.provider_item_id,
        mime_type=item.mime_type,
        decrypted_credential=given,
        metadata=item.metadata,
    )
    assert found is not None
    return found[0].decode()
