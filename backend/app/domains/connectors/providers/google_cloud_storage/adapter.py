"""Google Cloud Storage adapter.

Cloud Storage has no list of changes that a read-only sign-in can ask for, but its listing is
complete, ordered by name, and strongly consistent. So a delta lists everything too, which
finds new and changed files, and then asks for a full pass, which also finds what is gone.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.google_cloud_storage.client import (
    MAX_RESULTS,
    StorageClient,
)
from app.domains.connectors.providers.google_cloud_storage.config import (
    StorageConfig,
    chosen_buckets,
    is_bucket_name,
    is_project_id,
    mime_for,
    parse_config,
)
from app.domains.connectors.providers.google_cloud_storage.normalizer import (
    bucket_of,
    normalize,
    object_id,
    require,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

# A bucket can hold long stretches without a document. The engine stops after many pages
# without news, so one page looks through some of them.
_MAX_REQUESTS = 10


class GoogleCloudStorageAdapter(ConnectorProviderAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # Object names by item id, from the listing to the download that follows it.
        self._names: ScopedMemory[str] = ScopedMemory(max_entries=50_000, ttl_seconds=3600)

    def _client(self, credential: dict[str, Any]) -> StorageClient:
        return StorageClient(str(credential.get("access_token") or ""), self._transport)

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
        items, following = await self._read(
            "full",
            organization_id=organization_id,
            connection_id=connection_id,
            source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return ItemPage(items=items, next_cursor=following, has_more=following is not None)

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
        items, following = await self._read(
            "delta",
            organization_id=organization_id,
            connection_id=connection_id,
            source_id=provider_source_id,
            credential=decrypted_credential,
            cursor=cursor,
            page_size=page_size,
        )
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in items],
            next_cursor=following,
            has_more=following is not None,
            full_pass_needed=following is None,
        )

    async def _read(
        self,
        kind: str,
        *,
        organization_id: str,
        connection_id: str,
        source_id: str | None,
        credential: dict[str, Any],
        cursor: dict[str, Any],
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], dict[str, Any] | None]:
        """One page of documents and the cursor of the next one, None at the end."""
        config = parse_config(credential, source_id=source_id)
        # The cursor of the last full pass starts a delta, and settings can change while a run
        # waits. Its token then belongs to another list, and this one starts at the top.
        place = {"pass": kind, "settings": config.fingerprint()}
        token = cursor.get("token") if cursor.items() >= place.items() else None
        organization, connection = UUID(organization_id), UUID(connection_id)
        found: list[NormalizedExternalItem] = []
        limit = page_size
        async with self._client(credential) as client:
            for _ in range(_MAX_REQUESTS):
                entries, token = await client.list_objects(
                    config.bucket, prefix=config.prefix, limit=limit, token=token
                )
                for entry in entries:
                    item = normalize(
                        entry, config, organization_id=organization, connection_id=connection
                    )
                    if item is not None:
                        found.append(item)
                        self._names.put(credential, item.provider_item_id, entry["name"])
                if found or token is None:
                    break
                limit = MAX_RESULTS
        return found, None if token is None else {**place, "token": token}

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        # The bucket comes from the item: a schedule can have a bucket of its own.
        config = parse_config(decrypted_credential, source_id=bucket_of(provider_item_id))
        async with self._client(decrypted_credential) as client:
            name = self._names.get(decrypted_credential, provider_item_id)
            if name is None:
                name = await self._find_name(client, config, decrypted_credential, provider_item_id)
            resolved = mime_for(name, config.file_types)
            if resolved is None:
                return None
            content = await client.download(config.bucket, name, config.max_bytes)
        return None if content is None else (content, name.rpartition("/")[2], resolved)

    async def _find_name(
        self,
        client: StorageClient,
        config: StorageConfig,
        credential: dict[str, Any],
        item_id: str,
    ) -> str:
        """The name behind an id that is not in memory, such as after a restart: the listing
        is read until it appears, and what was read is kept for the next download."""
        token = None
        while True:
            entries, following = await client.list_objects(
                config.bucket, prefix=config.prefix, token=token
            )
            names = [require(entry, "name") for entry in entries]
            for name in names:
                if mime_for(name, config.file_types):
                    self._names.put(credential, object_id(config.bucket, name), name)
            for name in names:
                if object_id(config.bucket, name) == item_id:
                    return name
            if following is None:
                raise ConnectorContentError("The file is not in the bucket any more")
            if following == token:
                raise ConnectorProviderUnavailableError(
                    "Google Cloud Storage sent the same page again"
                )
            token = following

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The bucket with the searched name, else the buckets of the project with that id.

        Google lists buckets per project only, and a sign-in for storage cannot list projects.
        """
        wanted = (query or "").strip().lower().removeprefix("gs://").partition("/")[0]
        if not wanted:
            chosen = [name for name in chosen_buckets(decrypted_credential) if is_bucket_name(name)]
            return SourcePage(sources=[_hint(), *map(_bucket, chosen)])
        async with self._client(decrypted_credential) as client:
            if not cursor and is_bucket_name(wanted):
                try:
                    await client.list_objects(wanted, limit=1)
                    return SourcePage(sources=[_bucket(wanted)])
                except ConnectorPermissionError:
                    pass  # No such bucket, or not for this account.
            if not is_project_id(wanted):
                return SourcePage()
            try:
                entries, following = await client.list_buckets(
                    wanted, limit=page_size, token=cursor
                )
            except (ConnectorPermissionError, ConnectorContentError):
                if cursor:
                    raise
                return SourcePage()
        names = [require(entry, "name") for entry in entries]
        return SourcePage(
            sources=[_bucket(name) for name in names if is_bucket_name(name)],
            next_cursor=following,
        )


def _bucket(name: str) -> ExternalSource:
    return ExternalSource(
        provider_source_id=name,
        name=name,
        source_type="bucket",
        url=f"https://console.cloud.google.com/storage/browser/{name}",
    )


def _hint() -> ExternalSource:
    return ExternalSource(
        provider_source_id="search",
        name="Search for the name of a bucket or for a project ID",
        source_type="hint",
        metadata={"selectable": False},
    )
