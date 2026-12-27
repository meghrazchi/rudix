"""A small hand-written Canva for the connector tests."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.canva.adapter import CanvaConnectorAdapter

ORG = str(uuid4())
CONN = str(uuid4())
PDF = b"%PDF-1.7\nhello\n%%EOF"


def credential(**more: Any) -> dict[str, Any]:
    base = {"access_token": "placeholder-token", "folder_ids": ["top"], "connection_scope": "c1"}
    return {**base, **more}


def design(design_id: str, *, title: str | None = "Plan", at: int = 100) -> dict[str, Any]:
    entry: dict[str, Any] = {"id": design_id, "created_at": 1, "updated_at": at}
    if title is not None:
        entry["title"] = title
    return {"type": "design", "design": entry}


def folder(folder_id: str, name: str = "Sub") -> dict[str, Any]:
    return {"type": "folder", "folder": {"id": folder_id, "name": name}}


class FakeCanva:
    """``folders`` maps a folder id to its rows; a test changes them or overrides a path."""

    def __init__(self) -> None:
        self.folders: dict[str, list[dict[str, Any]]] = {
            "root": [folder("top", "Product"), folder("other", "Marketing")],
            "top": [folder("sub"), design("d1"), design("d2", title=None)],
            "sub": [design("d3")],
        }
        self.formats: dict[str, Any] = {"pdf": {}, "png": {}}
        self.jobs: list[dict[str, Any]] = [{"status": "success"}]
        self.files: list[bytes] = [PDF]
        self.override: dict[str, httpx.Response] = {}
        self.requests: list[httpx.Request] = []

    def adapter(self) -> CanvaConnectorAdapter:
        return CanvaConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.override:
            return self.override[path]
        if request.url.host == "export-download.canva.com":
            return httpx.Response(200, content=self.files[int(path.rsplit("/", 1)[1])])
        parts = path.removeprefix("/rest/v1/").split("/")
        if parts[0] == "folders" and parts[-1] == "items":
            return self._items(request, parts[1])
        if parts[0] == "folders":
            return httpx.Response(200, json={"folder": {"id": parts[1], "name": "Shared"}})
        if parts[-1] == "export-formats":
            return httpx.Response(200, json={"formats": self.formats})
        return self._job()

    def _items(self, request: httpx.Request, folder_id: str) -> httpx.Response:
        if folder_id not in self.folders:
            return httpx.Response(404, json={"code": "folder_not_found"})
        rows = self.folders[folder_id]
        start = int(request.url.params.get("continuation", "0"))
        end = start + int(request.url.params["limit"])
        more = {"continuation": str(end)} if end < len(rows) else {}
        return httpx.Response(200, json={"items": rows[start:end], **more})

    def _job(self) -> httpx.Response:
        job = dict(self.jobs.pop(0) if len(self.jobs) > 1 else self.jobs[0])
        job.setdefault("id", "job-1")
        if job["status"] == "success":
            job.setdefault(
                "urls",
                [
                    f"https://export-download.canva.com/f/{number}?signature=placeholder"
                    for number in range(len(self.files))
                ],
            )
        return httpx.Response(200, json={"job": job})


async def pass_over(
    adapter: CanvaConnectorAdapter,
    cred: dict[str, Any],
    *,
    cursor: dict | None = None,
    delta: bool = False,
    page_size: int = 2,
) -> tuple[list[Any], Any]:
    """All items of a pass and its last page."""
    call = adapter.delta_sync if delta else adapter.list_items
    items: list[Any] = []
    current = cursor or {}
    for _ in range(100):
        page = await call(
            organization_id=ORG,
            connection_id=CONN,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=cred,
            cursor=current,
            page_size=page_size,
        )
        items.extend(page.items)
        if not page.has_more:
            return items, page
        current = page.next_cursor
    raise AssertionError("the pass never ends")


async def full_pass(fake: FakeCanva, cred: dict[str, Any] | None = None) -> tuple[list[Any], dict]:
    adapter = fake.adapter()
    items: list[Any] = []
    cursor: dict = {}
    for _ in range(100):
        page = await adapter.list_items(
            organization_id=ORG,
            connection_id=CONN,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=cred or credential(),
            cursor=cursor,
            page_size=2,
        )
        items.extend(page.items)
        if not page.has_more:
            return items, cursor
        cursor = page.next_cursor or {}
    raise AssertionError("the pass never ends")
