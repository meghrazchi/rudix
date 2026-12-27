"""The Azure DevOps adapter: the connector contract on top of the walker."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from app.domains.connectors.providers.azure_devops import discovery, git, pulls, work_items
from app.domains.connectors.providers.azure_devops.client import AzureDevOpsClient
from app.domains.connectors.providers.azure_devops.config import (
    AzureDevOpsSettings,
    ProjectRef,
    guid,
    number,
    parse_project,
)
from app.domains.connectors.providers.azure_devops.walker import (
    Changes,
    FullPassNeeded,
    Memories,
    Walker,
    is_between_runs,
)
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AzureDevOpsAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now
        self._pauses: ScopedMemory[float] = ScopedMemory(ttl_seconds=3600)
        self._memories = Memories(
            texts=ScopedMemory(max_entries=200),
            files=ScopedMemory(max_entries=20),
            sources=ScopedMemory(max_entries=100),
        )

    def _client(self, credential: dict) -> AzureDevOpsClient:
        return AzureDevOpsClient(credential, pauses=self._pauses, transport=self._transport)

    async def _next_page(
        self,
        *,
        organization_id: str,
        provider_source_id: str | None,
        credential: dict,
        cursor: dict,
        page_size: int,
    ) -> Changes:
        settings = AzureDevOpsSettings.load(credential, provider_source_id)
        async with self._client(credential) as client:
            walker = Walker(
                client,
                settings,
                credential=credential,
                memories=self._memories,
                organization_id=organization_id,
                page_size=page_size,
                now=self._now(),
            )
            return await walker.next_page(cursor)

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
        """Full pass. It ends with an empty page, because the engine keeps the cursor of the
        last request: that one then holds the state of every project for the first delta."""
        if is_between_runs(cursor):
            return ItemPage(items=[])
        try:
            page = await self._next_page(
                organization_id=organization_id,
                provider_source_id=provider_source_id,
                credential=decrypted_credential,
                cursor=cursor,
                page_size=page_size,
            )
        except FullPassNeeded:
            # Items already seen in this run may no longer be there: do not go on.
            raise ConnectorContentError(
                "Azure DevOps settings or repositories changed during the sync; "
                "the next sync starts again"
            ) from None
        items = [item for _, item in page.items if item is not None]
        return ItemPage(items=items, next_cursor=page.cursor, has_more=True)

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
        try:
            page = await self._next_page(
                organization_id=organization_id,
                provider_source_id=provider_source_id,
                credential=decrypted_credential,
                cursor=cursor,
                page_size=page_size,
            )
        except FullPassNeeded:
            return DeltaPage(full_pass_needed=True)
        return DeltaPage(
            items=[
                DeltaItem(provider_item_id=item_id, is_deleted=item is None, item=item)
                for item_id, item in page.items
            ],
            next_cursor=page.cursor,
            has_more=not page.finished,
        )

    async def download_file_content(
        self, *, provider_item_id: str, mime_type: str | None, decrypted_credential: dict
    ) -> tuple[bytes, str, str] | None:
        kind, _, rest = provider_item_id.partition(":")
        key, _, detail = rest.partition(":")
        project = parse_project(key)
        if kind not in {"workitem", "pull", "file", "page"} or project is None:
            return None
        text = self._memories.texts.pop(decrypted_credential, provider_item_id)
        if text is not None:
            return text.encode("utf-8"), "item.txt", "text/plain"
        async with self._client(decrypted_credential) as client:
            if kind in {"file", "page"}:
                content = await self._file(client, decrypted_credential, project, kind, detail)
                return content, "file.txt", "text/plain"
            if kind == "pull":
                text = await _pull_request(client, project, detail)
            else:
                text = await _work_item(client, project, detail)
        return text.encode("utf-8"), "item.txt", "text/plain"

    async def _file(
        self,
        client: AzureDevOpsClient,
        credential: dict,
        project: ProjectRef,
        kind: str,
        detail: str,
    ) -> bytes:
        raw_id, _, path = detail.partition(":")
        source_id = guid(raw_id)
        if source_id is None or not path.startswith("/"):
            raise _bad_id()
        # Many files of one repository follow each other; its branch is asked for once.
        key = (project.key, kind, source_id)
        found = self._memories.sources.get(credential, key)
        if found is None:
            name = "wiki" if kind == "page" else "repo"
            found = (await git.find_source(client, project, name, source_id),)
            self._memories.sources.put(credential, key, found)
        return await git.download_file(client, project, found[0], path)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        async with self._client(decrypted_credential) as client:
            return await discovery.discover(client, query=query, cursor=cursor, page_size=page_size)


def _bad_id() -> ConnectorContentError:
    return ConnectorContentError("Azure DevOps item id is not valid")


async def _work_item(client: AzureDevOpsClient, project: ProjectRef, detail: str) -> str:
    item = number(detail)
    if item is None:
        raise _bad_id()
    rows = await client.read_work_items(project, [item])
    document = await work_items.load_document(client, project, rows[0]) if rows else None
    if document is None:
        raise ConnectorContentError("Azure DevOps work item was deleted")
    return document.text


async def _pull_request(client: AzureDevOpsClient, project: ProjectRef, detail: str) -> str:
    raw_id, _, raw_number = detail.partition(":")
    repository_id, item = guid(raw_id), number(raw_number)
    if repository_id is None or item is None:
        raise _bad_id()
    row = await pulls.get_pull_request(client, project, repository_id, item)
    return (await pulls.load_document(client, project, repository_id, row)).text
