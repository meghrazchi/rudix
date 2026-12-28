"""The simulated Help Scout service behind a mock transport, with answers that can be replaced."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from app.domains.connectors.providers.help_scout.adapter import HelpScoutConnectorAdapter
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import DeltaItem
from tests.connector_simulation.providers.help_scout import HelpScout
from tests.connector_simulation.wire import Call

ORG = "00000000-0000-0000-0000-00000000000a"
CONNECTION = "00000000-0000-0000-0000-00000000000b"

# The account of the simulated service "alpha", and its groups.
ACCOUNT = str(sum(b"alpha"))
USERS = f"users:{ACCOUNT}"
INBOX = f"inbox:{ACCOUNT}:"

Replace = Callable[[Call], httpx.Response | None]


class Fake:
    def __init__(self) -> None:
        self.sim = HelpScout("alpha")
        self.calls: list[Call] = []
        self.replace: list[Replace] = []
        self.adapter = HelpScoutConnectorAdapter(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        request.read()
        call = Call.of(request)
        self.calls.append(call)
        for replace in self.replace:
            if (answer := replace(call)) is not None:
                return answer
        return self.sim.answer(call)

    def on(self, path: str, answer: Any, *, status: int = 200, **headers: str) -> None:
        """Every later call of ``path`` gets ``answer``: a body, raw bytes, or an exception."""

        def replace(call: Call) -> httpx.Response | None:
            if call.path != path:
                return None
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, bytes):
                return httpx.Response(status, content=answer, headers=headers)
            return httpx.Response(status, json=answer, headers=headers)

        self.replace.insert(0, replace)

    def credential(self, **settings: Any) -> dict[str, Any]:
        return {
            "service_account_json": self.sim.key_fields(),
            "connection_scope": "org:connection",
            **self.sim.settings,
            **settings,
        }

    def arguments(self, credential: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": credential or self.credential(),
            "page_size": 2,
        }

    async def full(
        self, credential: dict[str, Any] | None = None
    ) -> tuple[dict[str, NormalizedExternalItem], dict[str, Any]]:
        items: dict[str, NormalizedExternalItem] = {}
        cursor: dict[str, Any] = {}
        for _ in range(100):
            page = await self.adapter.list_items(**self.arguments(credential), cursor=cursor)
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, cursor
            assert page.next_cursor is not None
            cursor = page.next_cursor
        raise AssertionError("the full pass does not end")

    async def delta(
        self, cursor: dict[str, Any], credential: dict[str, Any] | None = None
    ) -> tuple[dict[str, DeltaItem], dict[str, Any], bool]:
        items: dict[str, DeltaItem] = {}
        for _ in range(100):
            page = await self.adapter.delta_sync(**self.arguments(credential), cursor=cursor)
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, page.next_cursor or {}, page.full_pass_needed
            assert page.next_cursor is not None
            cursor = page.next_cursor
        raise AssertionError("the delta does not end")

    async def download(
        self, item_id: str, credential: dict[str, Any] | None = None
    ) -> tuple[bytes, str, str] | None:
        return await self.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type="text/plain",
            decrypted_credential=credential or self.credential(),
        )
