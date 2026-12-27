"""A small handwritten Asana for the unit tests: answers by path, and every request recorded."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.asana.adapter import AsanaAdapter

ORG = "11111111-1111-1111-1111-111111111111"
CONNECTION = "22222222-2222-2222-2222-222222222222"
NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
BASE = "/api/1.0"
Handler = Callable[[httpx.Request], httpx.Response]


def ok(data: Any, offset: str | None = None) -> httpx.Response:
    page = {"offset": offset, "path": "/x", "uri": "https://evil.example.test/x"}
    return httpx.Response(200, json={"data": data, "next_page": page if offset else None})


def error(status: int, **headers: str) -> httpx.Response:
    return httpx.Response(status, headers=headers, json={"errors": [{"message": "private words"}]})


def project(gid: str = "1", privacy: str | None = "private", **changes: Any) -> dict[str, Any]:
    return {
        "gid": gid,
        "name": f"Project {gid}",
        "privacy_setting": privacy,
        "workspace": {"gid": "30"},
        **changes,
    }


def task(gid: str = "10", projects: tuple[str, ...] = ("1",), **changes: Any) -> dict[str, Any]:
    return {
        "gid": gid,
        "name": f"Task {gid}",
        "modified_at": "2026-12-01T10:00:00.000Z",
        "resource_subtype": "default_task",
        "projects": [{"gid": entry} for entry in projects],
        **changes,
    }


class FakeAsana:
    """``routes`` maps a path to an answer or a handler; comments and files default to none."""

    def __init__(self, **settings: Any) -> None:
        self.routes: dict[str, httpx.Response | Handler] = {}
        self.requests: list[httpx.Request] = []
        self.adapter = AsanaAdapter(transport=httpx.MockTransport(self._answer), now=lambda: NOW)
        self.credential: dict[str, Any] = {
            "access_token": "placeholder",
            "connection_scope": f"{ORG}:{CONNECTION}",
            "projects": ["1"],
            **settings,
        }

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix(BASE)
        found = self.routes.get(path)
        if found is None and (path.endswith("/stories") or path == "/attachments"):
            return ok([])
        if found is None:
            return error(404)
        if callable(found):
            return found(request)
        return httpx.Response(found.status_code, headers=found.headers, content=found.content)

    def asked(self, path: str) -> list[dict[str, str]]:
        return [dict(r.url.params) for r in self.requests if r.url.path == f"{BASE}{path}"]

    async def _page(self, name: str, cursor: dict[str, Any], page_size: int, source: Any) -> Any:
        return await getattr(self.adapter, name)(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=source,
            decrypted_credential=self.credential,
            cursor=json.loads(json.dumps(cursor)),
            page_size=page_size,
        )

    async def list_page(
        self, cursor: dict[str, Any], page_size: int = 100, source: str | None = None
    ) -> Any:
        return await self._page("list_items", cursor, page_size, source)

    async def delta_page(self, cursor: dict[str, Any], page_size: int = 100) -> Any:
        return await self._page("delta_sync", cursor, page_size, None)

    async def full(self, page_size: int = 100) -> tuple[dict[str, Any], dict[str, Any]]:
        """Items by id, and the cursor the engine keeps: that of the last request."""
        items: dict[str, Any] = {}
        cursor: dict[str, Any] = {}
        while True:
            page = await self.list_page(cursor, page_size)
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, cursor
            cursor = page.next_cursor

    async def delta(self, cursor: dict[str, Any], page_size: int = 100) -> tuple[Any, Any]:
        items: dict[str, Any] = {}
        while True:
            page = await self.delta_page(cursor, page_size)
            items.update({entry.provider_item_id: entry for entry in page.items})
            if not page.has_more:
                return items, page
            cursor = page.next_cursor

    async def text(self, item_id: str) -> str:
        found = await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=self.credential
        )
        assert found is not None
        return found[0].decode()
