"""An in-memory Gong for the connector tests (handwritten answers, no network)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.gong.adapter import GongAdapter
from app.domains.connectors.providers.gong.state import iso
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import DeltaItem, DeltaPage

ORG, CONNECTION = str(uuid4()), str(uuid4())
BASE = "https://us-1.api.gong.io"
CALLS, TRANSCRIPTS = "/v2/calls/extensive", "/v2/calls/transcript"
NOW = datetime(2026, 6, 30, 12, tzinfo=UTC)


def credential(connection: str = CONNECTION, **config: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder-token",
        "api_base_url": BASE,
        "connection_scope": f"{ORG}:{connection}",
        "workspaces": ["7"],
        "history_months": 1,
        **config,
    }


def party(name: str, user: str | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"p-{name}",
        "name": name,
        "userId": user,
        "speakerId": f"s-{name}",
        "affiliation": "Internal" if user else "External",
        "emailAddress": f"{name.lower()}@example.test",
        "phoneNumber": "+1 555 0100",
        "methods": ["Attendee"],
        **extra,
    }


def call(call_id: str, days_ago: float = 1, **meta: Any) -> dict[str, Any]:
    return {
        "metaData": {
            "id": call_id,
            "url": f"https://us-1.app.gong.io/call?id={call_id}",
            "title": f"Call {call_id}",
            "started": iso(NOW - timedelta(days=days_ago)),
            "duration": 600,
            "primaryUserId": "11",
            "language": "eng",
            "workspaceId": "7",
            "isPrivate": False,
            **meta,
        },
        "parties": [party("Olga", "11"), party("Bert")],
    }


def said(*lines: tuple[str, int, str]) -> list[dict[str, Any]]:
    return [
        {"speakerId": who, "sentences": [{"start": start, "end": start + 1, "text": text}]}
        for who, start, text in lines
    ]


def not_found(text: str) -> httpx.Response:
    return httpx.Response(404, json={"requestId": "r", "errors": [text]})


class FakeGong:
    def __init__(self, *calls: dict[str, Any]) -> None:
        self.calls = {entry["metaData"]["id"]: entry for entry in calls}
        self.transcripts = {number: said(("s-Olga", 0, f"words {number}")) for number in self.calls}
        self.workspaces: list[dict[str, Any]] = [{"id": "7", "name": "Sales"}]
        self.users: list[dict[str, Any]] = []
        self.profiles: list[dict[str, Any]] = []
        self.members: dict[str, list[dict[str, Any]]] = {}
        self.size = 100
        self.requests: list[httpx.Request] = []
        # Answers in place of the normal ones, by path; None means the normal one.
        self.instead: dict[str, Callable[[httpx.Request], httpx.Response | None]] = {}
        self.adapter = GongAdapter(httpx.MockTransport(self._answer))

    def add(self, entry: dict[str, Any], *lines: tuple[str, int, str]) -> None:
        number = entry["metaData"]["id"]
        self.calls[number] = entry
        self.transcripts[number] = said(*(lines or (("s-Olga", 0, f"words {number}"),)))

    def reply(self, path: str, status: int, **kwargs: Any) -> None:
        self.instead[path] = lambda _: httpx.Response(status, **kwargs)

    def asked(self, path: str) -> list[Any]:
        """The bodies of the requests to ``path``."""
        return [
            json.loads(r.content) if r.content else None
            for r in self.requests
            if r.url.path == path
        ]

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.instead and (answer := self.instead[path](request)) is not None:
            return answer
        if path == "/v2/workspaces":
            return httpx.Response(200, json={"workspaces": self.workspaces})
        if path == "/v2/users":
            return self._page("users", self.users, request.url.params.get("cursor"))
        if path == "/v2/all-permission-profiles":
            assert request.url.params["workspaceId"] == "7"
            return httpx.Response(200, json={"profiles": self.profiles})
        if path == "/v2/permission-profile/users":
            return httpx.Response(
                200, json={"users": self.members[request.url.params["profileId"]]}
            )
        return self._calls(path, json.loads(request.content))

    def _calls(self, path: str, body: dict[str, Any]) -> httpx.Response:
        chosen = body["filter"]
        if "callIds" in chosen:
            known = self.transcripts if path == TRANSCRIPTS else self.calls
            if missing := [i for i in chosen["callIds"] if i not in known]:
                return not_found(f"Not found: {', '.join(missing)}")
            ids = chosen["callIds"]
        else:
            ids = [
                number
                for number, entry in self.calls.items()
                if chosen["fromDateTime"] <= entry["metaData"]["started"] < chosen["toDateTime"]
            ]
            if not ids:
                return not_found("No calls found")
        if path == TRANSCRIPTS:
            rows = [{"callId": i, "transcript": self.transcripts[i]} for i in ids]
            return self._page("callTranscripts", rows, body.get("cursor"))
        return self._page("calls", [self.calls[i] for i in ids], body.get("cursor"))

    def _page(self, name: str, rows: list[Any], cursor: str | None) -> httpx.Response:
        start = int(cursor or 0)
        end = start + self.size
        records = {"cursor": str(end)} if end < len(rows) else {}
        return httpx.Response(200, json={"records": records, name: rows[start:end]})


def _args(cursor: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": credential(**config),
        "cursor": json.loads(json.dumps(cursor)),
        "page_size": 100,
    }


async def full_pass(
    fake: FakeGong, cursor: dict[str, Any] | None = None, **config: Any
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


async def delta_run(
    fake: FakeGong, cursor: dict[str, Any], **config: Any
) -> tuple[list[DeltaItem], DeltaPage]:
    items: list[DeltaItem] = []
    for _ in range(50):
        page = await fake.adapter.delta_sync(**_args(cursor, config))
        items += page.items
        assert page.next_cursor is not None
        if not page.has_more:
            return items, page
        assert not page.full_pass_needed
        cursor = page.next_cursor
    raise AssertionError("the changes do not end")


async def download(fake: FakeGong, call_id: str, **config: Any) -> Any:
    return await fake.adapter.download_file_content(
        provider_item_id=call_id,
        mime_type="text/plain",
        decrypted_credential=credential(**config),
    )
