"""A handwritten Aha! account for the connector tests."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.aha.adapter import AhaConnectorAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem

ORG = str(uuid4())
CONNECTION = str(uuid4())
TOKEN = "placeholder-token"
SITE = "https://acme.aha.io"


def credential(**settings: Any) -> dict[str, Any]:
    return {
        "access_token": TOKEN,
        "subdomain": "acme",
        "workspaces": ["1"],
        "connection_scope": CONNECTION,
        **settings,
    }


def record(number: int, *, ws: str = "1", **extra: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "name": f"Record {number}",
        "reference_num": f"A-{number}",
        "product_id": ws,
        "description": {"body": f"<p>Text {number}</p>"},
        "created_at": "2026-12-01T10:00:00Z",
        "updated_at": "2026-12-02T10:00:00Z",
        "url": f"{SITE}/features/A-{number}",
        "comments_count": 0,
        **extra,
    }


class FakeAha:
    def __init__(self) -> None:
        # Records by "<kind>:<id>"; a list shows those of its workspace.
        self.records: dict[str, dict[str, Any]] = {
            "feature:11": record(11),
            "feature:12": record(12),
        }
        self.listed_elsewhere: dict[str, str] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        self.users = [{"id": 1, "enabled": True}, {"id": 2, "enabled": False}]
        self.members = {
            "1": [
                {"role": 30, "user": {"id": 1, "email": "one@acme.example.test"}},
                {"role": 30, "user": {"id": 2, "email": "two@acme.example.test"}},
                {"role": 99, "user": {"id": 1}},
                {"role": 30},
            ]
        }
        self.products = [{"id": 1, "name": "Alpha", "url": f"{SITE}/products/A"}]
        # Path -> status, or a ready answer.
        self.fail: dict[str, int | httpx.Response] = {}
        self.calls: list[httpx.Request] = []

    def adapter(self) -> AhaConnectorAdapter:
        return AhaConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert request.method == "GET" and request.url.host == "acme.aha.io"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert "(http" in request.headers["User-Agent"]
        path = request.url.path.removeprefix("/api/v1")
        failure = self.fail.get(path)
        if isinstance(failure, int):
            return httpx.Response(failure, json={})
        if failure is not None:
            return failure
        parts = path.strip("/").split("/")
        if parts == ["products"]:
            return self._page(request, "products", self.products)
        if parts == ["users"]:
            return self._page(request, "users", self.users)
        if parts[0] == "products" and parts[2] == "users":
            if parts[1] not in self.members:
                return httpx.Response(404)
            return self._page(request, "project_users", self.members[parts[1]])
        if parts[0] == "products":
            kind, ws = parts[2][:-1], parts[1]
            # Only features and releases name their workspace in a list.
            named = kind in ("feature", "release")
            rows = [
                {"id": value["id"], **({"product_id": value.get("product_id")} if named else {})}
                for key, value in self.records.items()
                if key.startswith(f"{kind}:")
                and self.listed_elsewhere.get(key, value.get("product_id")) == ws
            ]
            return self._page(request, parts[2], rows)
        if parts[-1] == "comments":
            return self._page(request, "comments", self.comments.get(parts[1], []))
        found = self.records.get(f"{parts[0][:-1]}:{parts[1]}")
        if found is None:
            return httpx.Response(404)
        return httpx.Response(200, json={parts[0][:-1]: found})

    def _page(self, request: httpx.Request, key: str, rows: list[Any]) -> httpx.Response:
        page = int(request.url.params["page"])
        size = int(request.url.params["per_page"])
        total = max(1, -(-len(rows) // size))
        return httpx.Response(
            200,
            json={
                key: rows[(page - 1) * size : page * size],
                "pagination": {"total_pages": total, "current_page": page},
            },
        )


def arguments(cred: dict[str, Any], cursor: dict, page_size: int) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": cred,
        "cursor": cursor,
        "page_size": page_size,
    }


async def full(
    adapter: AhaConnectorAdapter, cred: dict[str, Any] | None = None, *, page_size: int = 10
) -> tuple[dict[str, NormalizedExternalItem], dict]:
    cred = cred or credential()
    cursor: dict = {}
    items: dict[str, NormalizedExternalItem] = {}
    for _ in range(200):
        page = await adapter.list_items(**arguments(cred, cursor, page_size))
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor
    raise AssertionError("the full pass never ends")


async def delta(
    adapter: AhaConnectorAdapter,
    cursor: dict,
    cred: dict[str, Any] | None = None,
    *,
    page_size: int = 10,
) -> tuple[dict[str, NormalizedExternalItem], list[str], dict | None, bool]:
    cred = cred or credential()
    items: dict[str, NormalizedExternalItem] = {}
    gone: list[str] = []
    for _ in range(200):
        page = await adapter.delta_sync(**arguments(cred, cursor, page_size))
        for entry in page.items:
            if entry.is_deleted:
                gone.append(entry.provider_item_id)
            else:
                assert entry.item is not None
                items[entry.provider_item_id] = entry.item
        if not page.has_more:
            return items, gone, page.next_cursor, page.full_pass_needed
        assert page.next_cursor is not None
        cursor = page.next_cursor
    raise AssertionError("the delta never ends")
