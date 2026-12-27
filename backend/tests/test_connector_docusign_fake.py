"""An in-memory DocuSign for the connector tests (handwritten answers, no network)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.docusign.adapter import DocuSignAdapter

ORG, CONNECTION = str(uuid4()), str(uuid4())
ACCOUNT = "11111111-1111-4111-8111-111111111111"
OTHER_ACCOUNT = "22222222-2222-4222-8222-222222222222"
ME = "33333333-3333-4333-8333-333333333333"
HOST = "eu.docusign.net"
AUTH_HOST = "account.docusign.com"
Reply = Callable[[httpx.Request], httpx.Response]


def guid(number: int) -> str:
    return f"aaaaaaaa-0000-4000-8000-{number:012d}"


def credential(**config: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder-token",
        "connection_scope": f"{ORG}:{CONNECTION}",
        **config,
    }


def ago(**span: float) -> str:
    return (datetime.now(UTC) - timedelta(**span)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


def recipient(number: int, **more: Any) -> dict[str, Any]:
    return {
        "name": f"Person {number}",
        "email": f"P{number}@example.test",
        "userId": guid(900 + number),
        "status": "completed",
        "routingOrder": "1",
        **more,
    }


def envelope(number: int, **more: Any) -> dict[str, Any]:
    when = more.pop("when", ago(days=10 - number / 100))
    return {
        "envelopeId": guid(number),
        "status": "completed",
        "emailSubject": f"Contract {number}",
        "statusChangedDateTime": when,
        "completedDateTime": when,
        "sentDateTime": "2026-01-02T03:04:05.1230000Z",
        "sender": {"userId": ME, "userName": "Me", "email": "me@example.test"},
        "enforceSignerVisibility": "false",
        "envelopeDocuments": [
            {"documentId": "1", "name": "Contract.docx", "type": "content"},
            {"documentId": "certificate", "name": "Summary", "type": "summary"},
        ],
        "folders": [{"type": "sentitems"}],
        **more,
    }


class FakeDocuSign:
    def __init__(self, *envelopes: dict[str, Any]) -> None:
        self.envelopes = list(envelopes)
        self.recipients: dict[str, Any] = {}
        self.user: dict[str, Any] = {
            "sub": ME,
            "email": "me@example.test",
            "accounts": [
                {"account_id": OTHER_ACCOUNT, "is_default": False, "base_uri": f"https://{HOST}"},
                {"account_id": ACCOUNT, "is_default": True, "base_uri": f"https://{HOST}"},
            ],
        }
        # Envelopes the search does not show although they exist.
        self.hidden: set[str] = set()
        # The last part of a path to a reply in place of the real one.
        self.replies: dict[str, Reply | httpx.Response] = {}
        self.headers: dict[str, str] = {}
        self.requests: list[httpx.Request] = []

    def adapter(self) -> DocuSignAdapter:
        return DocuSignAdapter(httpx.MockTransport(self.answer))

    def paths(self) -> list[str]:
        return [request.url.path.rsplit("/", 1)[-1] for request in self.requests]

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer placeholder-token"
        assert request.url.host in (AUTH_HOST, HOST)
        parts = request.url.path.strip("/").split("/")
        reply = self.replies.get(parts[-1])
        if reply is not None:
            return reply if isinstance(reply, httpx.Response) else reply(request)
        if parts[-1] == "userinfo":
            return httpx.Response(200, json=self.user)
        assert parts[:3] == ["restapi", "v2.1", "accounts"]
        if parts[-1] == "envelopes":
            return httpx.Response(200, json=self._search(request.url.params), headers=self.headers)
        if parts[-1] == "recipients":
            body = self.recipients.get(parts[-2], {"signers": []})
            return httpx.Response(200, json=body)
        if "documents" in parts:
            return httpx.Response(
                200, content=b"%PDF-1.7 text", headers={"Content-Type": "application/pdf"}
            )
        found = [row for row in self.envelopes if row["envelopeId"] == parts[-1]]
        return httpx.Response(200, json=found[0]) if found else httpx.Response(404)

    def _search(self, query: httpx.QueryParams) -> dict[str, Any]:
        rows = [row for row in self.envelopes if row["envelopeId"] not in self.hidden]
        if "envelope_ids" in query:
            wanted = query["envelope_ids"].split(",")
            return {"envelopes": [row for row in rows if row["envelopeId"] in wanted]}
        since = datetime.fromisoformat(query["from_date"])
        rows = [
            row
            for row in rows
            if row["status"] in query["status"].split(",")
            and datetime.fromisoformat(row["statusChangedDateTime"]) >= since
        ]
        start, count = int(query["start_position"]), int(query["count"])
        shown = rows[start : start + count]
        more = start + len(shown) < len(rows)
        return {
            "totalSetSize": str(len(rows)),
            "nextUri": "https://evil.example.test/next" if more else None,
            **({"envelopes": shown} if shown else {}),
        }


def call(cursor: dict[str, Any], *, page_size: int = 100, **config: Any) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": credential(**config),
        "cursor": cursor,
        "page_size": page_size,
    }


async def full_pass(
    adapter: DocuSignAdapter, *, page_size: int = 100, **config: Any
) -> tuple[list[Any], dict[str, Any]]:
    """All items, and the cursor the engine keeps: that of the last request."""
    items: list[Any] = []
    cursor: dict[str, Any] = {}
    while True:
        page = await adapter.list_items(**call(cursor, page_size=page_size, **config))
        items += page.items
        if not page.has_more:
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor
