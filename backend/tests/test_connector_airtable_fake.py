"""The simulated Airtable behind one adapter, for the tests of the connector's parts."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from app.domains.connectors.providers.airtable.adapter import AirtableConnectorAdapter
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from tests.connector_simulation.providers.airtable import Airtable
from tests.connector_simulation.wire import Call

ORG = "00000000-0000-0000-0000-000000000001"
CONNECTION = "00000000-0000-0000-0000-000000000002"
SOURCE = "00000000-0000-0000-0000-000000000003"

Reply = httpx.Response | Exception


def refusal(code: str, status: int, **headers: str) -> httpx.Response:
    error = {"type": code, "message": "simulated"}
    return httpx.Response(status, json={"error": error}, headers=headers)


class Account:
    def __init__(self, **settings: Any) -> None:
        self.service = Airtable("alpha")
        self.service.auth.access = "placeholder"
        self.credential: dict[str, Any] = {
            "access_token": "placeholder",
            "connection_scope": "one",
            **self.service.settings,
            **settings,
        }
        self.calls: list[Call] = []
        # Route -> answers to give instead of the real one, first come first served.
        self.instead: dict[str, list[Reply]] = {}
        # Changes a real answer.
        self.twist: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self.adapter = AirtableConnectorAdapter(transport=httpx.MockTransport(self._answer))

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
            self.twist[name](body)
            return httpx.Response(200, json=body)
        return answer

    def names(self) -> list[str]:
        return [self.service.route_name(call) for call in self.calls]

    def _context(self, source: str | None) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": SOURCE if source else None,
            "provider_source_id": source,
            "decrypted_credential": self.credential,
        }

    async def page(
        self,
        cursor: dict[str, Any],
        page_size: int = 50,
        *,
        source: str | None = None,
        delta: bool = False,
    ) -> Any:
        read = self.adapter.delta_sync if delta else self.adapter.list_items
        return await read(cursor=cursor, page_size=page_size, **self._context(source))

    async def full(
        self, page_size: int = 50, *, cursor: dict[str, Any] | None = None, **how: Any
    ) -> dict[str, Any]:
        """All items by id."""
        found: dict[str, Any] = {}
        cursor = cursor or {}
        while True:
            page = await self.page(cursor, page_size, **how)
            found |= {item.provider_item_id: item for item in page.items}
            if not page.has_more:
                return found
            cursor = page.next_cursor

    async def download(self, item_id: str) -> tuple[bytes, str, str] | None:
        return await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=self.credential
        )

    async def text(self, item_id: str) -> str:
        found = await self.download(item_id)
        assert found is not None
        return found[0].decode()

    async def members(self, *group_ids: str) -> dict[str, set[str | None]]:
        groups = await self.adapter.fetch_group_members(
            group_ids=group_ids, decrypted_credential=self.credential
        )
        return {group.group_id: {person.email for person in group.members} for group in groups}


async def test_the_adapter_keeps_the_contract() -> None:
    account = Account()
    await run_adapter_contract_suite(
        account.adapter,
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=account.credential,
    )
