"""Contentful adapter: joins settings, client, listing, and changes for the sync engine."""

from __future__ import annotations

from uuid import UUID

import httpx

from app.domains.connectors.providers.contentful import changes
from app.domains.connectors.providers.contentful.client import ContentfulClient, contentful_client
from app.domains.connectors.providers.contentful.config import (
    Account,
    Settings,
    parse_account,
    parse_settings,
    require_types,
)
from app.domains.connectors.providers.contentful.content import read_content
from app.domains.connectors.providers.contentful.normalizer import Scope
from app.domains.connectors.providers.contentful.render import ALL_LOCALES
from app.domains.connectors.providers.contentful.schema import Schema, read_schema, read_types
from app.domains.connectors.providers.contentful.walker import MAX_PAGE, State, Walker
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

_BASE = ("fp", "token", "stamp")


def _base(state: State) -> State:
    """What the next run needs to find changes."""
    return {name: state.get(name) for name in _BASE}


class ContentfulConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # The content model only, so that a download need not read it for every entry.
        # Kept briefly: a text written with old field names would stay until its next change.
        self._schemas: ScopedMemory[Schema] = ScopedMemory(ttl_seconds=60)

    async def _schema(
        self, client: ContentfulClient, credential: dict, fingerprint: str, *, fresh: bool = False
    ) -> Schema:
        found = None if fresh else self._schemas.get(credential, fingerprint)
        if found is None:
            found = await read_schema(client)
            self._schemas.put(credential, fingerprint, found)
        return found

    @staticmethod
    def _setup(credential: dict, source_id: str | None) -> tuple[Account, Settings, str]:
        account = parse_account(credential)
        settings = require_types(parse_settings(credential, source_id=source_id))
        return account, settings, settings.fingerprint(account)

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
        account, settings, fingerprint = self._setup(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with contentful_client(account, self._transport) as client:
            if cursor.get("fp") != fingerprint or cursor.get("phase") != "full":
                # Taken before anything is listed, so that nothing falls in between.
                schema = await self._schema(client, decrypted_credential, fingerprint, fresh=True)
                _check_language(settings, schema)
                state = {
                    "phase": "full",
                    "fp": fingerprint,
                    "token": await changes.start_token(client),
                    "stamp": await changes.stamp(client, schema),
                }
                return ItemPage(items=[], next_cursor=state, has_more=True)
            schema = await self._schema(client, decrypted_credential, fingerprint)
            walker = Walker(client, settings, schema, scope)
            items, state = await walker.page(cursor, min(page_size, MAX_PAGE))
        if state.pop("done"):
            return ItemPage(items=items)
        return ItemPage(items=items, next_cursor=state, has_more=True)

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
        account, settings, fingerprint = self._setup(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with contentful_client(account, self._transport) as client:
            if cursor.get("phase") != "walk" or cursor.get("fp") != fingerprint:
                return await self._begin(
                    client, decrypted_credential, settings, fingerprint, cursor
                )
            schema = await self._schema(client, decrypted_credential, fingerprint)
            walker = Walker(client, settings, schema, scope)
            items, state = await walker.page(cursor, min(page_size, MAX_PAGE))
        done = state.pop("done")
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in items],
            next_cursor=_base(state) if done else state,
            has_more=not done,
            full_pass_needed=done and bool(state.get("full")),
        )

    async def _begin(
        self,
        client: ContentfulClient,
        credential: dict,
        settings: Settings,
        fingerprint: str,
        cursor: dict,
    ) -> DeltaPage:
        """Removals first; then, when something was published, the listing again."""
        schema = await self._schema(client, credential, fingerprint, fresh=True)
        _check_language(settings, schema)
        stamp = await changes.stamp(client, schema)
        # A position of another space or of other settings is not used.
        same = cursor.get("fp") == fingerprint
        token = str(cursor.get("token") or "") if same else ""
        changed = not same or cursor.get("stamp") != stamp
        removed: list[str] = []
        full = not same
        if token:
            found = await changes.removals(client, token)
            if found is None:
                full, token = True, await changes.start_token(client)
            else:
                removed, token = found
                there = await changes.still_there(client, removed)
                if there:
                    full = True  # published again, or a removal in another environment
                    removed = [item_id for item_id in removed if item_id not in there]
                if there is None:
                    full, removed = True, []
                full = full or changes.unexplained(cursor.get("stamp"), stamp, removed)
        else:
            # Without the list of removals only a full pass shows what is gone.
            token = await changes.start_token(client)
            full = full or changed
        state: State = {"fp": fingerprint, "token": token, "stamp": stamp}
        items = [DeltaItem(item_id, is_deleted=True) for item_id in removed]
        if not changed:
            return DeltaPage(items=items, next_cursor=state, full_pass_needed=full)
        before = cursor.get("stamp") if same else None
        since = before[-1] if isinstance(before, list) and before else None
        walk = {**state, "phase": "walk", "full": full, "since": since}
        return DeltaPage(items=items, next_cursor=walk, has_more=True)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        account = parse_account(decrypted_credential)
        settings = parse_settings(decrypted_credential)
        async with contentful_client(account, self._transport) as client:
            schema = await self._schema(client, decrypted_credential, settings.fingerprint(account))
            return await read_content(client, settings, schema, provider_item_id)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        account = parse_account(decrypted_credential)
        async with contentful_client(account, self._transport) as client:
            types = await read_types(client)
        wanted = (query or "").strip().casefold()
        return SourcePage(
            sources=[
                ExternalSource(
                    provider_source_id=kind.id,
                    name=kind.name,
                    source_type="content_type",
                    url=account.app_url(f"content_types/{kind.id}"),
                )
                for kind in types.values()
                if wanted in kind.name.casefold()
            ]
        )


def _check_language(settings: Settings, schema: Schema) -> None:
    if settings.locale not in ("", ALL_LOCALES, *schema.locales):
        raise ConnectorPermissionError(
            "The chosen language does not exist in this Contentful environment."
        )


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    source = UUID(external_source_id) if external_source_id else None
    return Scope(UUID(organization_id), UUID(connection_id), source)
