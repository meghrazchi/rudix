"""The simulated Wrike account behind ``httpx.MockTransport``, for the Wrike connector tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx

from app.domains.connectors.providers.wrike.adapter import WrikeAdapter
from tests.connector_simulation.providers.wrike import Wrike
from tests.connector_simulation.wire import Call

Override = Callable[[httpx.Request], httpx.Response | None]


class Account:
    def __init__(self, **config: Any) -> None:
        self.service = Wrike("alpha")
        self.service.auth.access = "placeholder"
        self.override: Override | None = None
        self.calls: list[httpx.Request] = []
        self.credential: dict[str, Any] = {
            "access_token": "placeholder",
            "host": "www.wrike.com",
            "connection_scope": f"org:{uuid4()}",
            **self.service.settings,
            **config,
        }
        self.organization_id = str(uuid4())
        self.adapter = self.new_adapter()

    def new_adapter(self) -> WrikeAdapter:
        # A little ahead: the simulated service stamps its changes one second apart.
        return WrikeAdapter(
            transport=httpx.MockTransport(self.handle),
            now=lambda: datetime.now(UTC) + timedelta(minutes=1),
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if self.override is not None:
            answer = self.override(request)
            if answer is not None:
                return answer
        return self.service.answer(Call.of(request))

    def on(self, suffix: str, status: int = 200, **kwargs: Any) -> None:
        """Answers every call whose path ends in ``suffix`` with something else."""
        self.override = lambda request: (
            httpx.Response(status, **kwargs) if request.url.path.endswith(suffix) else None
        )

    def _arguments(self, cursor: dict, page_size: int) -> dict[str, Any]:
        return {
            "organization_id": self.organization_id,
            "connection_id": str(uuid4()),
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": self.credential,
            "cursor": cursor,
            "page_size": page_size,
        }

    async def full(self, page_size: int = 20) -> tuple[dict, dict]:
        """Every item of a full pass by id, and the cursor of its last request."""
        items: dict = {}
        cursor: dict = {}
        for _ in range(100):
            page = await self.adapter.list_items(**self._arguments(cursor, page_size))
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, cursor
            cursor = page.next_cursor or {}
        raise AssertionError("the full pass does not end")

    async def delta(self, cursor: dict, page_size: int = 20) -> tuple[dict, dict, bool]:
        """Changes by id (None: removed), the next cursor, and if a full pass is wanted."""
        items: dict = {}
        for _ in range(100):
            page = await self.adapter.delta_sync(**self._arguments(cursor, page_size))
            items.update({d.provider_item_id: d.item for d in page.items})
            if not page.has_more:
                return items, page.next_cursor or {}, page.full_pass_needed
            cursor = page.next_cursor or {}
        raise AssertionError("the delta does not end")

    async def download(self, item_id: str, metadata: dict | None = None) -> Any:
        return await self.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type=None,
            decrypted_credential=self.credential,
            metadata=metadata,
        )

    async def members(self, *groups: str) -> dict[str, set[str]]:
        found = await self.adapter.fetch_group_members(
            group_ids=list(groups), decrypted_credential=self.credential
        )
        return {g.group_id: {m.email.split("@")[0] for m in g.members} for g in found}
