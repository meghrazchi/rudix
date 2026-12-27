"""The simulated monday.com behind one adapter, for the tests of the connector's parts."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.monday.adapter import MondayConnectorAdapter
from app.domains.connectors.services.provider_adapter import DeltaItem
from tests.connector_simulation.providers.monday import Monday
from tests.connector_simulation.wire import Call

ORG = "00000000-0000-0000-0000-000000000001"
CONNECTION = "00000000-0000-0000-0000-000000000002"
SOURCE = "00000000-0000-0000-0000-000000000003"

Reply = httpx.Response | Exception


def refusal(code: str, status: int = 200, **details: Any) -> httpx.Response:
    body = {"errors": [{"message": "simulated", "extensions": {"code": code, **details}}]}
    return httpx.Response(status, json=body)


class Account:
    def __init__(self, **settings: Any) -> None:
        self.service = Monday("alpha")
        self.service.auth.access = "placeholder"
        self.credential: dict[str, Any] = {
            "access_token": "placeholder",
            "connection_scope": "one",
            **self.service.settings,
            **settings,
        }
        self.calls: list[Call] = []
        # Operation -> answers to give instead of the real one, first come first served.
        self.instead: dict[str, list[Reply]] = {}
        # Changes the ``data`` of a real answer.
        self.twist: dict[str, Callable[[dict[str, Any]], None]] = {}
        self.adapter = MondayConnectorAdapter(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        call = Call.of(request)
        name = self.service.route_name(call)
        self.calls.append(call)
        if self.instead.get(name):
            reply = self.instead[name].pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        answer = self.service.answer(call)
        if name in self.twist:
            body = answer.json()
            self.twist[name](body["data"])
            return httpx.Response(200, json=body)
        return answer

    def names(self) -> list[str]:
        return [self.service.route_name(call) for call in self.calls]

    def variables(self, name: str) -> list[dict[str, Any]]:
        return [
            call.json["variables"] for call in self.calls if self.service.route_name(call) == name
        ]

    @property
    def _context(self) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": self.credential,
        }

    async def page(self, cursor: dict[str, Any], page_size: int = 50, **context: Any) -> Any:
        given = {**self._context, **context}
        return await self.adapter.list_items(cursor=cursor, page_size=page_size, **given)

    async def full(
        self, cursor: dict[str, Any] | None = None, page_size: int = 50
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """All items by id, and the cursor the next delta starts from."""
        found: dict[str, Any] = {}
        cursor = cursor or {}
        while True:
            page = await self.page(cursor, page_size)
            found |= {item.provider_item_id: item for item in page.items}
            if not page.has_more:
                return found, cursor
            cursor = page.next_cursor

    async def change_page(self, cursor: dict[str, Any], page_size: int = 50) -> Any:
        return await self.adapter.delta_sync(cursor=cursor, page_size=page_size, **self._context)

    async def delta(
        self, cursor: dict[str, Any], page_size: int = 50
    ) -> tuple[dict[str, DeltaItem], Any]:
        """All changes by id, and the last page."""
        found: dict[str, DeltaItem] = {}
        while True:
            page = await self.change_page(cursor, page_size)
            found |= {item.provider_item_id: item for item in page.items}
            if not page.has_more:
                return found, page
            cursor = page.next_cursor

    async def text(self, item_id: str) -> str:
        found = await self.download(item_id)
        assert found is not None
        return found[0].decode()

    async def download(self, item_id: str) -> tuple[bytes, str, str] | None:
        return await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=self.credential
        )


def test_items_belong_to_the_given_organization() -> None:
    from app.domains.connectors.providers.monday.normalizer import Scope, item_record
    from app.domains.connectors.schemas.access import ItemAccess

    scope = Scope(UUID(ORG), UUID(CONNECTION), UUID(SOURCE))
    record = item_record(scope, {"id": "1"}, "text", ItemAccess.unknown())
    assert (str(record.organization_id), str(record.connection_id)) == (ORG, CONNECTION)
    assert str(record.external_source_id) == SOURCE
    assert record.title == "Item 1"
