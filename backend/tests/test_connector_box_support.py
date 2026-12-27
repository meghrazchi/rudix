"""A handwritten in-memory Box account served over ``httpx.MockTransport`` (no network)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.box.adapter import BoxConnectorAdapter

ORG = str(uuid4())
CONN = str(uuid4())
TOKEN = "placeholder-token"


def user(user_id: str) -> dict[str, Any]:
    return {"type": "user", "id": user_id, "login": f"u{user_id}@example.test"}


def collab(target: dict[str, Any], role: str = "viewer", **extra: Any) -> dict[str, Any]:
    return {"status": "accepted", "role": role, "accessible_by": target, **extra}


class FakeBox:
    def __init__(self) -> None:
        self.folders: dict[str, dict[str, Any]] = {}
        self.files: dict[str, dict[str, Any]] = {}
        self.collabs: dict[str, list[dict[str, Any]]] = {}
        self.groups: dict[str, list[dict[str, Any]]] = {}
        self.events: list[dict[str, Any]] = []
        self.fail: dict[str, httpx.Response] = {}
        self.requests: list[httpx.Request] = []
        self.redirect = "https://dl.boxcloud.com/d/{id}"
        self.page = 100

    def add_folder(self, folder_id: str, parent: str = "0", **extra: Any) -> None:
        self.folders[folder_id] = {
            "type": "folder",
            "id": folder_id,
            "name": f"Folder {folder_id}",
            "parent_id": parent,
            "owned_by": user("100"),
            "item_status": "active",
            **extra,
        }

    def add_file(self, file_id: str, parent: str, name: str = "", **extra: Any) -> None:
        self.files[file_id] = {
            "type": "file",
            "id": file_id,
            "name": name or f"doc{file_id}.txt",
            "parent_id": parent,
            "owned_by": user("100"),
            "item_status": "active",
            "size": 10,
            "sha1": f"sha-{file_id}",
            "modified_at": "2026-01-01T00:00:00-07:00",
            "has_collaborations": False,
            **extra,
        }

    def event(self, name: str, kind: str, item_id: str) -> None:
        self.events.append({"event_type": name, "source": {"type": kind, "id": item_id}})

    def paths(self, prefix: str) -> list[str]:
        return [r.url.path for r in self.requests if r.url.path.startswith(prefix)]

    def adapter(self) -> BoxConnectorAdapter:
        return BoxConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def _path_collection(self, parent: str) -> dict[str, Any]:
        chain: list[dict[str, str]] = []
        while parent != "0":
            chain.insert(0, {"id": parent})
            parent = self.folders[parent]["parent_id"]
        return {"entries": [{"id": "0"}, *chain]}

    def _marker(self, request: httpx.Request, entries: list[Any]) -> httpx.Response:
        start = int(request.url.params.get("marker") or 0)
        end = start + min(self.page, int(request.url.params["limit"]))
        following = str(end) if end < len(entries) else None
        return httpx.Response(200, json={"entries": entries[start:end], "next_marker": following})

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.url.host != "api.box.com":
            return httpx.Response(200, content=b"file-bytes")
        assert request.headers["authorization"] == f"Bearer {TOKEN}"
        path = path.removeprefix("/2.0")
        if path in self.fail:
            return self.fail[path]
        parts = path.strip("/").split("/")
        params = request.url.params
        if path == "/events":
            position = params["stream_position"]
            if position == "now":
                return httpx.Response(
                    200, json={"entries": [], "next_stream_position": len(self.events)}
                )
            chunk = self.events[int(position) : int(position) + 2]
            return httpx.Response(
                200,
                json={"entries": chunk, "next_stream_position": int(position) + len(chunk)},
            )
        if path == "/search":
            found = [f for f in self.folders.values() if params["query"] in f["name"]]
            offset = int(params["offset"])
            chunk = found[offset : offset + int(params["limit"])]
            return httpx.Response(200, json={"entries": chunk, "total_count": len(found)})
        if parts[-1] == "collaborations":
            return self._marker(request, self.collabs.get(f"{parts[0][:-1]}:{parts[1]}", []))
        if parts[0] == "groups":
            if parts[1] not in self.groups:
                return httpx.Response(404)
            offset = int(params["offset"])
            members = self.groups[parts[1]]
            chunk = [{"user": m} for m in members[offset : offset + int(params["limit"])]]
            return httpx.Response(200, json={"entries": chunk, "total_count": len(members)})
        if parts[0] == "folders" and parts[-1] == "items":
            children = [
                item
                for item in [*self.folders.values(), *self.files.values()]
                if item["parent_id"] == parts[1] and item["item_status"] == "active"
            ]
            return self._marker(request, children)
        if parts[0] == "files" and parts[-1] == "content":
            return httpx.Response(302, headers={"location": self.redirect.format(id=parts[1])})
        store = self.folders if parts[0] == "folders" else self.files
        item = store.get(parts[1])
        if item is None:
            return httpx.Response(404)
        return httpx.Response(
            200, json={**item, "path_collection": self._path_collection(item["parent_id"])}
        )


def standard_box() -> FakeBox:
    """Folder 10 (chosen) holds two files and subfolder 11 with one file; folder 20 is not chosen."""
    box = FakeBox()
    box.add_folder("10")
    box.add_folder("11", "10")
    box.add_folder("20")
    box.add_file("1", "10")
    box.add_file("2", "10", "photo.png")
    box.add_file("3", "11")
    box.add_file("4", "20")
    box.collabs["folder:10"] = [collab(user("200"))]
    box.collabs["folder:11"] = [collab({"type": "group", "id": "900"}, "editor")]
    box.groups["900"] = [user("300")]
    return box


def credential(**extra: Any) -> dict[str, Any]:
    base = {"access_token": TOKEN, "connection_scope": f"{ORG}:{CONN}", "folder_ids": ["10"]}
    return {**base, **extra}


def call_args(cursor: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONN,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": credential(),
        "cursor": cursor,
        "page_size": 100,
        **extra,
    }


async def full_pass(
    adapter: BoxConnectorAdapter, **extra: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Every item by id, and the cursor the engine would store (the last page request)."""
    items: dict[str, Any] = {}
    cursor: dict[str, Any] = {}
    while True:
        page = await adapter.list_items(**call_args(cursor, **extra))
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            assert page.next_cursor is None
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor


async def delta_pass(
    adapter: BoxConnectorAdapter, cursor: dict[str, Any], **extra: Any
) -> tuple[list[Any], dict[str, Any]]:
    changes: list[Any] = []
    while True:
        page = await adapter.delta_sync(**call_args(cursor, **extra))
        changes.extend(page.items)
        cursor_after = {} if page.full_pass_needed else dict(page.next_cursor or cursor)
        if not (page.has_more and page.next_cursor is not None):
            return changes, cursor_after
        cursor = dict(page.next_cursor)
