"""Front adapter: knowledge base articles and, when chosen, conversations of shared inboxes.

``walk`` lists, ``records`` reads single items and keeps private mail out. A list by page token
can skip an entry while others move, so what was not listed is read by id before it is removed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any, ClassVar
from uuid import UUID

import httpx

from app.domains.connectors.providers.front.access import (
    INBOX_GROUP_PREFIX,
    TEAMMATES_GROUP,
    conversation_access,
    people,
)
from app.domains.connectors.providers.front.client import (
    FrontClient,
    FrontNotFoundError,
    front_client,
    is_id,
)
from app.domains.connectors.providers.front.config import parse_settings
from app.domains.connectors.providers.front.normalizer import (
    ARTICLE,
    CONVERSATION,
    Scope,
    article_text,
    article_title,
    conversation_title,
)
from app.domains.connectors.providers.front.records import (
    read_access,
    read_article,
    read_conversation,
    read_transcript,
)
from app.domains.connectors.providers.front.registration import KNOWLEDGE_BASE
from app.domains.connectors.providers.front.walk import Cursor, Walk, done, first_state
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
    SourcePage,
)

# The engine stops reading groups at the first limit, and the next run starts again with the
# same ones. So a pause of a minute, Front's window, is waited for here.
_GROUP_WAIT = 60
_GROUP_WAITS = 2


class FrontConnectorAdapter(ConnectorProviderAdapter):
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
        _no_source(provider_source_id)
        settings = parse_settings(decrypted_credential)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with front_client(decrypted_credential, self._transport) as client:
            state: Cursor = (
                dict(cursor)
                if cursor.get("phase") == "walk"
                else first_state(settings, await _company(client), None)
            )
            found = await Walk(client, settings, scope, state, page_size).step()
        if not state["queue"]:
            state = done(state)
        # The last cursor starts the next delta, so there is always one more, empty page.
        return ItemPage(items=found.items, next_cursor=state, has_more=True)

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
        _no_source(provider_source_id)
        settings = parse_settings(decrypted_credential)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with front_client(decrypted_credential, self._transport) as client:
            state: Cursor = dict(cursor)
            if state.get("phase") not in ("walk", "confirm"):
                company = await _company(client)
                known = state.get("known")
                if state.get("company") != company or not isinstance(known, dict):
                    return DeltaPage(full_pass_needed=True)
                state = first_state(settings, company, known)
            walk = Walk(client, settings, scope, state, page_size)
            found = await (walk.step() if state["phase"] == "walk" else walk.confirm())
        items = [DeltaItem(item.provider_item_id, item=item) for item in found.items]
        items += [DeltaItem(item_id, is_deleted=True) for item_id in found.gone]
        if state["phase"] == "walk" and not state["queue"]:
            gone = sorted(set(state["before"]) - set(state["known"]))
            if is_too_much_missing(len(gone), len(state["before"])):
                return DeltaPage(items=items, full_pass_needed=True)
            state.update(phase="confirm", gone=gone)
        if state["phase"] == "confirm" and not state["gone"]:
            state = done(state)
        return DeltaPage(items=items, next_cursor=state, has_more=state["phase"] != "done")

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        _no_source(provider_source_id)
        settings = parse_settings(decrypted_credential)
        gone: set[str] = set()
        async with front_client(decrypted_credential, self._transport) as client:
            for item in items:
                kind, _, number = item.provider_item_id.partition(":")
                try:
                    if await read_access(client, kind, number, settings) is None:
                        gone.add(item.provider_item_id)
                except ConnectorContentError:
                    continue  # too large to read, so not known to be gone
        return gone

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        kind, _, number = provider_item_id.partition(":")
        prefix = {ARTICLE: "kba_", CONVERSATION: "cnv_"}.get(kind)
        if prefix is None or not is_id(number, prefix):
            return None
        settings = parse_settings(decrypted_credential)
        async with front_client(decrypted_credential, self._transport) as client:
            try:
                if kind == ARTICLE:
                    article = await read_article(client, number, settings)
                    if article is None:
                        return None
                    record, access = article
                    title, text = article_title(record), article_text(record)
                else:
                    read = await read_conversation(client, number, settings)
                    if read is None:
                        return None
                    record, inboxes = read
                    access = conversation_access(inboxes)
                    title = conversation_title(record)
                    text = await read_transcript(client, record, settings)
            except FrontNotFoundError as exc:
                raise ConnectorContentError("The Front item no longer exists.") from exc
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
        return Download(text.encode("utf-8"), f"{name}.txt", "text/plain", access)

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        result: list[GroupMembers] = []
        waits = 0
        async with front_client(decrypted_credential, self._transport) as client:
            left = list(group_ids)
            while left:
                group_id = left[0]
                try:
                    members = await _members(client, group_id)
                except ConnectorRateLimitError as exc:
                    waits += 1
                    wait = exc.retry_after_seconds or _GROUP_WAIT
                    if wait > _GROUP_WAIT or waits > _GROUP_WAITS:
                        raise
                    await asyncio.sleep(wait)
                    continue
                except FrontNotFoundError:
                    members = GroupMembers(group_id=group_id)
                except (ConnectorPermissionError, ConnectorContentError):
                    members = None  # cannot be read: the stored members stay, for a while
                left.pop(0)
                if members is not None:
                    result.append(members)
        return result

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The knowledge base and the shared inboxes; individual inboxes are not offered."""
        async with front_client(decrypted_credential, self._transport) as client:
            inboxes = await client.every("/inboxes", "inb_", limit=None)
        sources = [ExternalSource(KNOWLEDGE_BASE, "Knowledge base articles", "knowledge_base")]
        sources += [
            ExternalSource(row["id"], str(row.get("name") or "").strip() or row["id"], "inbox")
            for row in inboxes
            if row.get("is_private") is False
        ]
        wanted = (query or "").strip().casefold()
        return SourcePage([source for source in sources if wanted in source.name.casefold()])


async def _members(client: FrontClient, group_id: str) -> GroupMembers | None:
    if group_id == TEAMMATES_GROUP:
        rows = await client.every("/teammates", "tea_", limit=None)
    else:
        inbox_id = group_id.removeprefix(INBOX_GROUP_PREFIX)
        if inbox_id == group_id or not is_id(inbox_id, "inb_"):
            return None
        inbox = await client.get(f"/inboxes/{inbox_id}")
        if inbox.get("is_private") is not False:
            return GroupMembers(group_id=group_id)
        rows = await client.every(f"/inboxes/{inbox_id}/teammates", "tea_", limit=None)
    return GroupMembers(group_id=group_id, members=people(rows))


async def _company(client: FrontClient) -> str:
    """The company the token belongs to; a token never covers several."""
    company: Any = (await client.get("/me")).get("id")
    if not is_id(company, "cmp_"):
        raise ConnectorProviderUnavailableError("Front did not say which company this is.")
    return str(company)


def _no_source(provider_source_id: str | None) -> None:
    if provider_source_id:
        # Going on would sync everything that is chosen for a part of it.
        raise ConnectorPermissionError("Front connections have no separate sources.")


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )
