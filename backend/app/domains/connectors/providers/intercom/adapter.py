"""Intercom adapter: help center articles, internal articles, and, if chosen, conversations.

``listing`` reads the pages. A list by page number can skip an entry while others are deleted,
so what a full pass did not see is read by id before it is removed (``listing_may_omit``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import UUID

import httpx

from app.domains.connectors.providers.intercom.access import (
    TEAMMATES,
    article_access,
    conversation_access,
    teammate_group,
    teammates_only,
)
from app.domains.connectors.providers.intercom.client import (
    IntercomClient,
    IntercomNotFoundError,
    intercom_client,
    records,
)
from app.domains.connectors.providers.intercom.config import Settings, parse_settings
from app.domains.connectors.providers.intercom.listing import (
    Cursor,
    Listing,
    conversation_in_scope,
    find_gone,
    live_help_centers,
    read_conversation,
)
from app.domains.connectors.providers.intercom.normalizer import (
    ARTICLE,
    CONVERSATION,
    INTERNAL,
    Scope,
    text_of,
    title_of,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
)


class IntercomConnectorAdapter(ConnectorProviderAdapter):
    listing_may_omit: ClassVar[bool] = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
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
        if cursor.get("phase") == "done":
            return ItemPage(items=[])
        settings = parse_settings(decrypted_credential)
        async with intercom_client(decrypted_credential, self._transport) as client:
            workspace = cursor.get("workspace") or await _workspace(client, settings)
            scope = _scope(settings, workspace, organization_id, connection_id, external_source_id)
            listing = Listing(client, settings, scope, page_size)
            state: Cursor = dict(cursor) if "phase" in cursor else listing.begin(workspace)
            step = await listing.step(state)
        # The last cursor starts the next delta, so there is always one more page, an empty one.
        return ItemPage(items=step.items, next_cursor=step.state, has_more=True)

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
        settings = parse_settings(decrypted_credential)
        async with intercom_client(decrypted_credential, self._transport) as client:
            starts = cursor.get("phase", "done") == "done"
            workspace = str(cursor.get("workspace") or "")
            if starts:
                current = await _workspace(client, settings)
                if current != workspace:
                    # Signed in to another workspace, or a cursor that says nothing.
                    return DeltaPage(full_pass_needed=True)
            scope = _scope(settings, workspace, organization_id, connection_id, external_source_id)
            listing = Listing(client, settings, scope, page_size)
            step = await listing.step(listing.begin(workspace, cursor) if starts else dict(cursor))
        items = [DeltaItem(item.provider_item_id, item=item) for item in step.items]
        items += [DeltaItem(item_id, is_deleted=True) for item_id in step.gone]
        if step.full_pass_needed:
            return DeltaPage(items=items, full_pass_needed=True)
        return DeltaPage(
            items=items, next_cursor=step.state, has_more=step.state["phase"] != "done"
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = parse_settings(decrypted_credential)
        async with intercom_client(decrypted_credential, self._transport) as client:
            return await find_gone(client, settings, [item.provider_item_id for item in items])

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        kind, _, number = provider_item_id.partition(":")
        if kind not in (ARTICLE, INTERNAL, CONVERSATION) or not number.isdecimal():
            return None
        settings = parse_settings(decrypted_credential)
        async with intercom_client(decrypted_credential, self._transport) as client:
            try:
                if kind == ARTICLE:
                    record = await client.get(f"/articles/{int(number)}")
                    if record.get("state") != "published":
                        return None
                    access = article_access(record, await live_help_centers(client))
                elif kind == INTERNAL:
                    record = await client.get(f"/internal_articles/{int(number)}")
                    access = teammates_only()
                else:
                    record = await read_conversation(client, int(number))
                    if not conversation_in_scope(record, settings, datetime.now(UTC)):
                        return None
                    access = conversation_access(record)
            except IntercomNotFoundError as exc:
                raise ConnectorContentError("Intercom item no longer exists") from exc
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title_of(kind, record))
        content = text_of(kind, record).encode("utf-8")
        return Download(content, f"{name[:100]}.txt", "text/plain", access)

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if TEAMMATES not in group_ids:
            return []
        async with intercom_client(decrypted_credential, self._transport) as client:
            try:
                admins = records(await client.get("/admins"), "admins")
                connected = await client.get("/me")
            except ConnectorPermissionError:
                return []
        return [teammate_group(admins, connected)]


def _scope(
    settings: Settings,
    workspace: str,
    organization_id: str,
    connection_id: str,
    external_source_id: str | None,
) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
        f"https://{settings.address}/a/apps/{workspace}",
    )


async def _workspace(client: IntercomClient, settings: Settings) -> str:
    """The id of the workspace the token belongs to; a token never covers several."""
    app: Any = (await client.get("/me")).get("app")
    code = app.get("id_code") if isinstance(app, Mapping) else None
    if not isinstance(code, str) or not (code.isascii() and code.replace("_", "").isalnum()):
        raise ConnectorProviderUnavailableError("Intercom did not say which workspace this is")
    region = app.get("region")
    if region is not None and region != settings.region:
        raise ConnectorPermissionError(
            "This Intercom workspace is in another region. "
            "Connect again and choose the address you see when you are signed in"
        )
    return code
