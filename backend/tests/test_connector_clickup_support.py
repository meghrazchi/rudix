"""A ClickUp answering from the simulated service, with answers a test can replace."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.clickup.adapter import ClickUpAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import DeltaPage, ItemPage, MissingItem
from tests.connector_simulation.providers.clickup import ClickUp
from tests.connector_simulation.wire import Call

ORG, CONNECTION = str(uuid4()), str(uuid4())
TOKEN = "placeholder-token"
Reply = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]


class Fake:
    def __init__(self) -> None:
        self.service = ClickUp("alpha")
        self.service.auth.access = TOKEN
        self.requests: list[httpx.Request] = []
        # Path ending -> what is answered instead.
        self.replies: dict[str, Reply] = {}
        self.adapter = ClickUpAdapter(transport=httpx.MockTransport(self._handle))
        self.credential: dict[str, Any] = {
            "access_token": TOKEN,
            "connection_scope": f"{ORG}:{CONNECTION}",
            **self.service.settings,
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        for ending, reply in self.replies.items():
            if request.url.path.endswith(ending):
                if isinstance(reply, Exception):
                    raise reply
                return reply(request) if callable(reply) else reply
        return self.service.answer(Call.of(request))

    def _arguments(self, cursor: dict, source: str | None = None) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": source,
            "decrypted_credential": self.credential,
            "cursor": cursor,
            "page_size": 100,
        }

    async def page(self, cursor: dict, source: str | None = None) -> ItemPage:
        return await self.adapter.list_items(**self._arguments(cursor, source))

    async def delta(self, cursor: dict) -> DeltaPage:
        return await self.adapter.delta_sync(**self._arguments(cursor))

    async def full(self) -> tuple[dict[str, NormalizedExternalItem], dict]:
        found: dict[str, NormalizedExternalItem] = {}
        cursor: dict = {}
        for _ in range(50):
            page = await self.page(cursor)
            found.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return found, cursor
            assert page.next_cursor is not None
            cursor = page.next_cursor
        raise AssertionError("the full pass does not end")

    async def changes(self, cursor: dict) -> tuple[dict[str, NormalizedExternalItem], dict]:
        found: dict[str, NormalizedExternalItem] = {}
        for _ in range(50):
            page = await self.delta(cursor)
            assert not page.full_pass_needed
            found.update({d.provider_item_id: d.item for d in page.items if d.item})
            assert page.next_cursor is not None
            cursor = page.next_cursor
            if not page.has_more:
                return found, cursor
        raise AssertionError("the changes do not end")

    async def gone(self, *ids: str) -> set[str]:
        return await self.adapter.find_gone(
            items=[MissingItem(item_id, "issue") for item_id in ids],
            provider_source_id=None,
            decrypted_credential=self.credential,
        )

    async def download(self, item_id: str) -> Any:
        return await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=self.credential
        )

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def ok(body: Any, **headers: str) -> httpx.Response:
    return httpx.Response(200, json=body, headers=headers)
