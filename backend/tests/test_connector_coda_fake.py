"""The simulated Coda account behind a transport, for the Coda tests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.coda.adapter import CodaConnectorAdapter
from app.domains.connectors.services.provider_adapter import ItemPage
from tests.connector_simulation.providers.coda import Coda
from tests.connector_simulation.wire import Call

Override = Callable[[httpx.Request], httpx.Response | None]
IDS = {"organization_id": str(uuid4()), "connection_id": str(uuid4())}


class Account:
    """The simulated account behind a transport, with answers a test may replace."""

    def __init__(self) -> None:
        self.service = Coda("alpha")
        self.override: Override = lambda request: None
        self.paths: list[str] = []
        self.adapter = CodaConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "docs.superhuman.com" and request.method == "GET"
        self.paths.append(request.url.path.removeprefix("/apis/v1/"))
        request.read()
        return self.override(request) or self.service.answer(Call.of(request))

    def fail(self, part: str, status: int) -> None:
        """Every path that ends in ``part`` gets ``status``."""
        self.override = lambda r: httpx.Response(status) if r.url.path.endswith(part) else None

    def body(self, part: str, body: Any) -> None:
        self.override = lambda r: (
            httpx.Response(200, json=body) if r.url.path.endswith(part) else None
        )

    def credential(self, **settings: Any) -> dict[str, Any]:
        return {
            "api_token": self.service.auth.access,
            "connection_scope": "one",
            **self.service.settings,
            **settings,
        }

    async def page(
        self, cursor: dict[str, Any] | None = None, *, source: str | None = None, **settings: Any
    ) -> ItemPage:
        return await self.adapter.list_items(
            **IDS,
            external_source_id=str(uuid4()) if source else None,
            provider_source_id=source,
            decrypted_credential=self.credential(**settings),
            cursor=cursor or {},
            page_size=2,
        )

    async def everything(self, **settings: Any) -> dict[str, Any]:
        items, cursor = {}, None
        for _ in range(50):
            page = await self.page(cursor, **settings)
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items
            cursor = page.next_cursor
        raise AssertionError("the listing does not end")
