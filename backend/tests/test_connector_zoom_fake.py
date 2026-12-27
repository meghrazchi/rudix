"""An in-memory Zoom for the connector tests (handwritten answers, no network)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

import httpx

from app.domains.connectors.providers.zoom.adapter import ZoomAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import DeltaItem, DeltaPage

ORG, CONNECTION = str(uuid4()), str(uuid4())
ME: dict[str, Any] = {
    "id": "host-1",
    "email": "Olga@example.test",
    "verified": 1,
    "status": "active",
}
VTT = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:02.000\nOlga: hello\n"


def credential(**config: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder-token",
        "connection_scope": f"{ORG}:{CONNECTION}",
        "history_months": 1,
        **config,
    }


def text_file(file_id: str = "t1", **extra: Any) -> dict[str, Any]:
    return {
        "id": file_id,
        "file_type": "TRANSCRIPT",
        "file_size": 60,
        "status": "completed",
        "recording_start": "2026-01-02T03:04:05Z",
        "download_url": f"https://acme.zoom.us/rec/download/{file_id}",
        **extra,
    }


def meeting(uuid: str, **extra: Any) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "topic": f"Meeting {uuid}",
        "host_id": "host-1",
        "type": 2,
        "start_time": "2026-01-02T03:04:05Z",
        "duration": 30,
        "share_url": "https://acme.zoom.us/rec/share/abc",
        "recording_files": [text_file()],
        **extra,
    }


class FakeZoom:
    """The first list request of a run gets ``pages``; every other range is empty."""

    def __init__(self, *uuids: str) -> None:
        self.me = dict(ME)
        self.meetings = {uuid: meeting(uuid) for uuid in uuids}
        self.size = 100
        self.requests: list[httpx.Request] = []
        # Answers in place of the normal ones, by path.
        self.instead: dict[str, Callable[[httpx.Request], httpx.Response]] = {}
        self.adapter = ZoomAdapter(httpx.MockTransport(self._answer))

    def reply(self, path: str, status: int, json: Any = None, **kwargs: Any) -> None:
        self.instead[path] = lambda _: httpx.Response(status, json=json, **kwargs)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.instead:
            return self.instead[path](request)
        if path == "/v2/users/me":
            return httpx.Response(200, json=self.me)
        if path == "/v2/users/me/recordings":
            return self._list(request)
        if path.startswith("/v2/meetings/"):
            uuid = unquote(path.removeprefix("/v2/meetings/").removesuffix("/recordings"))
            if uuid not in self.meetings:
                return httpx.Response(404, json={"code": 3301})
            return httpx.Response(200, json=self.meetings[uuid])
        return httpx.Response(200, text=VTT)

    def _list(self, request: httpx.Request) -> httpx.Response:
        newest = max(r.url.params["to"] for r in self.requests if "to" in r.url.params)
        rows = list(self.meetings.values()) if request.url.params["to"] == newest else []
        start = int(request.url.params.get("next_page_token", "0"))
        end = start + self.size
        token = str(end) if end < len(rows) else ""
        return httpx.Response(200, json={"meetings": rows[start:end], "next_page_token": token})

    def paths(self) -> list[str]:
        return [request.url.raw_path.decode().split("?")[0] for request in self.requests]


def _args(cursor: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": credential(**config),
        "cursor": cursor,
        "page_size": 100,
    }


async def full_pass(
    fake: FakeZoom, cursor: dict[str, Any] | None = None, **config: Any
) -> tuple[list[NormalizedExternalItem], dict[str, Any]]:
    """All items, and the cursor the engine keeps: that of the last request."""
    items: list[NormalizedExternalItem] = []
    cursor = cursor or {}
    for _ in range(50):
        page = await fake.adapter.list_items(**_args(cursor, config))
        items += page.items
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None and page.next_cursor != cursor
        cursor = page.next_cursor
    raise AssertionError("the full pass does not end")


async def delta_page(fake: FakeZoom, cursor: dict[str, Any], **config: Any) -> DeltaPage:
    return await fake.adapter.delta_sync(**_args(cursor, config))


async def delta_run(
    fake: FakeZoom, cursor: dict[str, Any], **config: Any
) -> tuple[list[DeltaItem], DeltaPage]:
    items: list[DeltaItem] = []
    for _ in range(50):
        page = await delta_page(fake, cursor, **config)
        items += page.items
        assert page.next_cursor is not None
        if not page.has_more:
            return items, page
        assert not page.full_pass_needed
        cursor = page.next_cursor
    raise AssertionError("the changes do not end")


async def download(fake: FakeZoom, uuid: str) -> tuple[bytes, str, str] | None:
    return await fake.adapter.download_file_content(
        provider_item_id=uuid, mime_type="text/plain", decrypted_credential=credential()
    )
