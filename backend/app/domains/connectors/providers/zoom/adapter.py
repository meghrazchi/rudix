"""Zoom adapter: transcripts of the cloud recordings of the person who signed in."""

from __future__ import annotations

import httpx

from app.domains.connectors.providers.zoom.client import ZoomClient, ZoomRefusedError
from app.domains.connectors.providers.zoom.config import parse_config, read_token
from app.domains.connectors.providers.zoom.normalizer import (
    document_text,
    meeting_uuid,
    transcript_files,
)
from app.domains.connectors.providers.zoom.state import SyncState
from app.domains.connectors.providers.zoom.transcript import is_vtt
from app.domains.connectors.providers.zoom.walker import Walker
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

# A day of talking is about one megabyte.
MAX_TRANSCRIPT_BYTES = 20 * 1024 * 1024
MAX_PARTS = 20


class ZoomAdapter(ConnectorProviderAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        config = parse_config(decrypted_credential)
        async with ZoomClient(read_token(decrypted_credential), self._transport) as client:
            walker = Walker(
                client,
                config,
                await client.me(),
                organization_id=organization_id,
                connection_id=connection_id,
            )
            earlier = SyncState.from_cursor(cursor)
            state = walker.resume(earlier) if earlier else walker.begin()
            # The last page is empty, so that its cursor, which the engine keeps for the next
            # run, holds every meeting that was seen.
            if state.done:
                return ItemPage(items=[])
            items = await walker.step(state, page_size)
        return ItemPage(items=items, next_cursor=state.to_cursor(), has_more=True)

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        config = parse_config(decrypted_credential)
        async with ZoomClient(read_token(decrypted_credential), self._transport) as client:
            walker = Walker(
                client,
                config,
                await client.me(),
                organization_id=organization_id,
                connection_id=connection_id,
            )
            earlier = SyncState.from_cursor(cursor)
            if earlier is None or earlier.done:
                state = walker.begin()
                state.follow(earlier)
            else:
                state = walker.resume(earlier)
            items = await walker.step(state, page_size)
        changes = [DeltaItem(provider_item_id=item.provider_item_id, item=item) for item in items]
        if state.done:
            changes += [
                DeltaItem(provider_item_id=uuid, is_deleted=True) for uuid in state.take_gone()
            ]
        return DeltaPage(
            items=changes,
            next_cursor=state.to_cursor(),
            has_more=not state.done,
            full_pass_needed=state.done and state.stale,
        )

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        async with ZoomClient(read_token(decrypted_credential), self._transport) as client:
            try:
                # Zoom makes new download addresses for every answer.
                meeting = await client.meeting_recordings(provider_item_id)
            except ZoomRefusedError as exc:
                raise ConnectorContentError("Zoom does not show this recording.") from exc
            files = transcript_files(meeting)
            if meeting_uuid(meeting) != provider_item_id or not files:
                raise ConnectorContentError("This Zoom recording has no transcript any more.")
            if len(files) > MAX_PARTS:
                raise ConnectorContentError("This Zoom recording has too many parts.")
            parts: list[str] = []
            left = MAX_TRANSCRIPT_BYTES
            for file in files:
                content = await client.download(str(file.get("download_url") or ""), left)
                left -= len(content)
                parts.append(content.decode("utf-8", "replace"))
        if not all(is_vtt(part) for part in parts):
            # A sign-in or maintenance page must not become a document.
            raise ConnectorContentError("The Zoom transcript has an unknown format.")
        text = document_text(meeting, parts)
        return (text.encode("utf-8"), "transcript.txt", "text/plain") if text else None
