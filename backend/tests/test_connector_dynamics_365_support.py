"""A Dataverse environment behind ``httpx.MockTransport``, for the Dynamics 365 tests.

The environment is the one of the connector simulation, so a call that Microsoft does not
document fails here too. ``replies`` puts other answers in front of it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx

from app.domains.connectors.providers.dynamics_365.adapter import DynamicsConnectorAdapter
from app.domains.connectors.services.provider_adapter import DeltaItem, DeltaPage
from tests.connector_simulation.providers.dynamics_365 import Dynamics
from tests.connector_simulation.wire import Call

ORG = "11111111-1111-1111-1111-111111111111"
CONNECTION = "22222222-2222-2222-2222-222222222222"
ALL = ["knowledge", "case", "account", "opportunity"]
Reply = Callable[[Call], httpx.Response | None]


class Environment:
    def __init__(self, **settings: Any) -> None:
        self.service = Dynamics("alpha")
        self.calls: list[Call] = []
        self.replies: list[Reply] = []
        self.settings = {"record_types": ALL, "history_months": 1, **settings}
        self.adapter = DynamicsConnectorAdapter(httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        call = Call.of(request)
        self.calls.append(call)
        for reply in self.replies:
            if (answer := reply(call)) is not None:
                return answer
        return self.service.answer(call)

    @property
    def credential(self) -> dict[str, Any]:
        return {
            "connection_scope": "one",
            "service_account_json": self.service.key_fields(),
            **self.settings,
        }

    def forget(self) -> None:
        self.adapter = DynamicsConnectorAdapter(httpx.MockTransport(self._answer))

    def common(self, cursor: dict[str, Any], page_size: int = 50) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": self.credential,
            "cursor": cursor,
            "page_size": page_size,
        }

    async def full(self, page_size: int = 50) -> tuple[dict[str, Any], dict[str, Any]]:
        """Items by id, and the cursor that the engine keeps."""
        items: dict[str, Any] = {}
        cursor: dict[str, Any] = {}
        for _ in range(100):
            page = await self.adapter.list_items(**self.common(cursor, page_size))
            items |= {item.provider_item_id: item for item in page.items}
            if not page.has_more:
                return items, cursor
            assert page.next_cursor is not None
            cursor = page.next_cursor
        raise AssertionError("the full pass does not end")

    async def delta(
        self, cursor: dict[str, Any], page_size: int = 50
    ) -> tuple[dict[str, DeltaItem], DeltaPage]:
        changes: dict[str, DeltaItem] = {}
        for _ in range(100):
            page = await self.adapter.delta_sync(**self.common(cursor, page_size))
            changes |= {entry.provider_item_id: entry for entry in page.items}
            if not page.has_more:
                return changes, page
            assert page.next_cursor is not None
            cursor = page.next_cursor
        raise AssertionError("the delta does not end")

    async def text(self, item_id: str) -> str | None:
        found = await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type="text/plain", decrypted_credential=self.credential
        )
        return None if found is None else found[0].decode()

    async def members(self, *group_ids: str) -> dict[str, set[str]]:
        groups = await self.adapter.fetch_group_members(
            group_ids=group_ids, decrypted_credential=self.credential
        )
        return {group.group_id: {m.provider_id for m in group.members} for group in groups}


def on(path_end: str, answer: Callable[[], httpx.Response], *, times: int = 1000) -> Reply:
    """Another answer for calls to an address that ends like this."""
    left = [times]

    def reply(call: Call) -> httpx.Response | None:
        if not call.path.endswith(path_end) or left[0] == 0:
            return None
        left[0] -= 1
        return answer()

    return reply


def rows(*values: dict[str, Any], **more: str) -> Callable[[], httpx.Response]:
    links = {f"@odata.{name}": link for name, link in more.items()}
    return lambda: httpx.Response(200, json={"value": list(values), **links})
