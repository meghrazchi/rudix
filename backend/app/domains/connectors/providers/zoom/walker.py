"""Reads the recordings of the connected person, one step at a time."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.zoom.access import host_access
from app.domains.connectors.providers.zoom.client import ZoomClient, ZoomRefusedError
from app.domains.connectors.providers.zoom.config import ZoomConfig
from app.domains.connectors.providers.zoom.normalizer import (
    meeting_uuid,
    normalize,
    transcript_files,
)
from app.domains.connectors.providers.zoom.state import SyncState
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

MAX_PAGE_SIZE = 300
# A step goes on over months without transcripts, but ends inside the time for one call.
_MAX_REQUESTS = 6
_MAX_RESETS = 3


def today() -> date:
    return datetime.now(UTC).date()


class Walker:
    def __init__(
        self,
        client: ZoomClient,
        config: ZoomConfig,
        me: Mapping[str, Any],
        *,
        organization_id: str,
        connection_id: str,
    ) -> None:
        user_id = me.get("id")
        if not isinstance(user_id, str) or not user_id:
            raise ConnectorProviderUnavailableError("Zoom did not say who is connected.")
        self.client = client
        self.config = config
        self.me = me
        self.organization_id = UUID(organization_id)
        self.connection_id = UUID(connection_id)
        material = f"{user_id}\n{config.history_months}"
        self.scope = hashlib.sha256(material.encode()).hexdigest()[:16]

    def begin(self) -> SyncState:
        return SyncState.start(self.scope, today(), self.config.history_months)

    def resume(self, state: SyncState) -> SyncState:
        """The state of a run under way, from the start when settings or account changed."""
        if state.scope == self.scope:
            return state
        again = self.begin()
        again.follow(state)
        again.resets = self._count_reset(state)
        return again

    @staticmethod
    def _count_reset(state: SyncState) -> int:
        if state.resets >= _MAX_RESETS:
            raise ConnectorProviderUnavailableError("The Zoom list of recordings keeps changing.")
        return state.resets + 1

    async def step(self, state: SyncState, page_size: int) -> list[NormalizedExternalItem]:
        """The next recordings with a transcript; sets ``state.done`` after the last ones."""
        items: dict[str, NormalizedExternalItem] = {}
        for _ in range(_MAX_REQUESTS):
            for meeting in await self._page(state, min(max(page_size, 1), MAX_PAGE_SIZE)):
                files = transcript_files(meeting)
                if not files:
                    continue
                items[meeting_uuid(meeting)] = normalize(
                    meeting,
                    files,
                    organization_id=self.organization_id,
                    connection_id=self.connection_id,
                    access=host_access(self.me, meeting),
                )
            if items or state.done:
                break
        state.remember(items)
        return list(items.values())

    async def _page(self, state: SyncState, page_size: int) -> list[dict[str, Any]]:
        first, last = state.range()
        try:
            answer = await self.client.recordings(
                first_day=first, last_day=last, page_size=page_size, token=state.token
            )
        except ZoomRefusedError as exc:
            if state.token is None or not exc.is_bad_request:
                raise
            # Page tokens live 15 minutes, a pause can be longer: read these weeks again.
            state.resets, state.token = self._count_reset(state), None
            return []
        meetings, token = answer.get("meetings"), answer.get("next_page_token")
        if not isinstance(meetings, list) or not isinstance(token, str):
            raise ConnectorProviderUnavailableError("Zoom sent an incomplete page.")
        if not all(isinstance(meeting, dict) for meeting in meetings):
            raise ConnectorProviderUnavailableError("Zoom sent an unexpected answer.")
        if token and token == state.token:
            raise ConnectorProviderUnavailableError("Zoom repeated a page.")
        state.advance(token or None)
        return meetings
