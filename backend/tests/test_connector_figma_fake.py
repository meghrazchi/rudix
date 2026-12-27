"""A handwritten in-memory Figma account served over ``httpx.MockTransport`` (no network)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.figma.adapter import FigmaConnectorAdapter

ORG = str(uuid4())
CONN = str(uuid4())
TOKEN = "placeholder-token"
Reply = httpx.Response | Callable[[httpx.Request], httpx.Response]


def credential(**settings: Any) -> dict[str, Any]:
    return {
        "access_token": TOKEN,
        "connection_scope": f"{ORG}:{CONN}",
        "sources": ["team:1"],
        **settings,
    }


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def layer(kind: str, name: str = "", *children: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"id": f"{kind}:{name}", "type": kind, "name": name, "children": [*children], **extra}


def words(text: str, x: float = 0, y: float = 0, **extra: Any) -> dict[str, Any]:
    box = {"x": x, "y": y, "width": 10, "height": 10}
    return {"type": "TEXT", "name": text, "characters": text, "absoluteBoundingBox": box, **extra}


def comment(number: str, text: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": number,
        "message": text,
        "created_at": "2026-05-01T10:00:00Z",
        "user": {"handle": "Ana"},
        "order_id": number,
        **extra,
    }


class FakeFigma:
    def __init__(self) -> None:
        # folder id -> (parent, file keys); team 1 holds the folders without a parent
        self.folders: dict[str, str] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.pages: dict[str, list[dict[str, Any]]] = {}
        self.comments: dict[str, list[dict[str, Any]]] = {}
        # Path -> an answer in place of the real one.
        self.fail: dict[str, Reply] = {}
        self.requests: list[httpx.Request] = []

    def add_file(self, key: str, folder: str, *, days: float = 1, text: str = "hello") -> None:
        self.files[key] = {
            "key": key,
            "name": f"File {key}",
            "last_modified": ago(days),
            "folder": folder,
        }
        self.pages[key] = [layer("CANVAS", "Start", words(text))]

    def adapter(self) -> FigmaConnectorAdapter:
        return FigmaConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def asked(self, part: str) -> int:
        return sum(part in str(request.url) for request in self.requests)

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.host == "api.figma.com"
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        self.requests.append(request)
        path = request.url.path
        if (reply := self.fail.get(path)) is not None:
            return reply(request) if callable(reply) else reply
        parts = path.strip("/").split("/")
        body: dict[str, Any] | None = None
        if path == "/v1/me":
            body = {"id": "7"}
        elif path == "/v2/teams/1/folders":
            body = {"name": "Design", "folders": self._inside("")}
        elif parts[:2] == ["v2", "folders"] and parts[2] in self.folders:
            body = {"name": f"Folder {parts[2]}"}
            if parts[3] == "folders":
                body["folders"] = self._inside(parts[2])
            else:
                body["files"] = [f for f in self.files.values() if f["folder"] == parts[2]]
        elif parts[:2] == ["v1", "files"] and parts[2] in self.files:
            body = self._file(parts[2], parts[3:], request.url.params)
        if body is None:
            return httpx.Response(404, json={"status": 404, "err": "Not found"})
        return httpx.Response(200, json=body)

    def _inside(self, parent: str) -> list[dict[str, Any]]:
        return [{"id": f, "name": f"Folder {f}"} for f, p in self.folders.items() if p == parent]

    def _file(self, key: str, rest: list[str], params: httpx.QueryParams) -> dict[str, Any]:
        name = self.files[key]["name"]
        if rest == ["comments"]:
            return {"comments": self.comments.get(key, [])}
        if rest == ["meta"]:
            return {"file": {"name": name}}
        about = {"name": name, "editorType": "figma", "version": "5"}
        if rest == ["nodes"]:
            page = next((p for p in self.pages[key] if p["id"] == params["ids"]), None)
            return {**about, "nodes": {params["ids"]: page and {"document": page}}}
        pages = self.pages[key]
        if params.get("depth"):
            pages = [{**page, "children": []} for page in pages]
        return {**about, "document": {"type": "DOCUMENT", "children": pages}}


async def pass_over(
    adapter: FigmaConnectorAdapter,
    cred: dict[str, Any],
    cursor: dict[str, Any] | None = None,
    *,
    page_size: int = 50,
    source: str | None = None,
) -> tuple[list[Any], Any]:
    """All pages of a full pass, or of a delta from ``cursor``: the entries and the last page
    (for a full pass: with the cursor the engine keeps)."""
    call = adapter.list_items if cursor is None else adapter.delta_sync
    at = cursor or {}
    found: list[Any] = []
    for _ in range(100):
        page = await call(
            organization_id=ORG,
            connection_id=CONN,
            external_source_id=None,
            provider_source_id=source,
            decrypted_credential=cred,
            cursor=at,
            page_size=page_size,
        )
        found += page.items
        if not page.has_more:
            if cursor is None:
                page.next_cursor = at
            return found, page
        assert page.next_cursor != at
        at = page.next_cursor
    raise AssertionError("the pass does not end")
