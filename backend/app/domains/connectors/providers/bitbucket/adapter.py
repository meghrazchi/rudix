"""The Bitbucket Cloud adapter: the connector contract on top of the walker."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

import httpx

from app.domains.connectors.providers.bitbucket.access import (
    item_access,
    own_account,
    parse_group_id,
    readers,
)
from app.domains.connectors.providers.bitbucket.client import (
    API_PATH,
    HOST,
    BitbucketClient,
    Params,
    api_path,
    readers_path,
)
from app.domains.connectors.providers.bitbucket.files import read_text
from app.domains.connectors.providers.bitbucket.normalizer import SITE
from app.domains.connectors.providers.bitbucket.pull_requests import (
    get_pull_request,
    load_document,
)
from app.domains.connectors.providers.bitbucket.repository import head_commit, read_repository
from app.domains.connectors.providers.bitbucket.settings import (
    UUID,
    BitbucketSettings,
    plain_uuid,
)
from app.domains.connectors.providers.bitbucket.walker import (
    Changes,
    FullPassNeeded,
    Walker,
    is_between_runs,
)
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    SourcePage,
)
from app.workers.base_task import TransientTaskError

MAX_MEMBER_PAGES = 500
MAX_WORKSPACE_PAGES = 10
MAX_REMEMBERED_BYTES = 64 * 1024
_ITEM_ID = re.compile(
    rf"(?:pull_request:(?P<home>{UUID}/{UUID})#(?P<number>[0-9]{{1,9}})"
    rf"|file:(?P<repo>{UUID}/{UUID}):(?P<path>.+))",
    re.DOTALL,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BitbucketAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now
        # A listed item was already read for its hash. Its text, with the readers of that moment,
        # serves the download that follows: Bitbucket allows only 1,000 calls an hour.
        self._listed: ScopedMemory[Download] = ScopedMemory(max_entries=200)
        # Access and newest commit of a repository, for many files in a row.
        self._heads: ScopedMemory[tuple[ItemAccess, str]] = ScopedMemory(ttl_seconds=60)

    def _client(self, credential: dict) -> BitbucketClient:
        return BitbucketClient(str(credential.get("access_token") or ""), transport=self._transport)

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        async with self._client(decrypted_credential) as client:
            return own_account(await client.get_object("/user"))

    async def _next_page(
        self,
        *,
        organization_id: str,
        provider_source_id: str | None,
        credential: dict,
        cursor: dict,
        page_size: int,
    ) -> Changes:
        def remember(item: NormalizedExternalItem, text: bytes | None) -> None:
            if text is None or item.access is None or len(text) > MAX_REMEMBERED_BYTES:
                self._listed.pop(credential, item.provider_item_id)
            else:
                download = Download(text, "document.txt", "text/plain", item.access)
                self._listed.put(credential, item.provider_item_id, download)

        settings = BitbucketSettings.load(credential, provider_source_id)
        async with self._client(credential) as client:
            walker = Walker(
                client,
                settings,
                organization_id=organization_id,
                page_size=page_size,
                now=self._now(),
                remember=remember,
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
        last request: that one then holds the state of every repository for the first delta."""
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
            # Items already seen in this run may no longer be selected: do not go on.
            raise ConnectorContentError(
                "Bitbucket settings changed during the sync; the next sync starts again"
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
        found = _ITEM_ID.fullmatch(provider_item_id)
        if found is None:
            return None
        if kept := self._listed.pop(decrypted_credential, provider_item_id):
            return kept
        async with self._client(decrypted_credential) as client:
            if found["repo"]:
                access, commit = await self._head(client, decrypted_credential, found["repo"])
                content = await read_text(client, found["repo"], commit, found["path"])
                if content is None:
                    raise ConnectorContentError("Bitbucket file holds no text or is too large")
            else:
                repository = await read_repository(client, found["home"])
                access = item_access(repository.mode, repository.key)
                entry = await get_pull_request(client, repository.key, int(found["number"]))
                content = (await load_document(client, repository, entry)).text.encode("utf-8")
        return Download(content, "document.txt", "text/plain", access)

    async def _head(
        self, client: BitbucketClient, credential: dict, key: str
    ) -> tuple[ItemAccess, str]:
        known = self._heads.get(credential, key)
        if known is None:
            repository = await read_repository(client, key)
            head = await head_commit(client, repository)
            if head is None:
                raise ConnectorContentError("Bitbucket repository has no files any more")
            known = (item_access(repository.mode, repository.key), head.sha)
            self._heads.put(credential, key, known)
        return known

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """People with an effective permission on each repository."""
        groups: list[GroupMembers] = []
        async with self._client(decrypted_credential) as client:
            for group in group_ids:
                key = parse_group_id(group)
                if key is None:
                    continue
                try:
                    people, cut = await client.get_all(
                        readers_path(key), max_pages=MAX_MEMBER_PAGES
                    )
                except (ConnectorPermissionError, ConnectorContentError):
                    continue
                except TransientTaskError:
                    if groups:  # keep what was read, so a removed person loses access now
                        return groups
                    raise
                if not cut:
                    groups.append(GroupMembers(group_id=group, members=readers(people)))
        return groups

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Repositories the signed-in person was given access to, one workspace after another.

        The cursor is ``<workspace id>|<address of the next page>``. A page may be empty although
        more follow.
        """
        params: Params = {"role": "member", "pagelen": max(10, min(page_size, 100))}
        if wanted := re.sub(r'["\\]', "", query or "").strip():
            params["q"] = f'name ~ "{wanted}"'
        async with self._client(decrypted_credential) as client:
            entries, _ = await client.get_all(
                api_path("user", "workspaces"), max_pages=MAX_WORKSPACE_PAGES
            )
            workspaces = sorted(
                found
                for entry in entries
                if isinstance(entry.get("workspace"), dict)
                and (found := plain_uuid(entry["workspace"].get("uuid")))
            )
            if not workspaces:
                return SourcePage()
            workspace, _, next_url = (cursor or workspaces[0]).partition("|")
            if workspace not in workspaces or (
                next_url and not next_url.startswith(f"https://{HOST}{API_PATH}/repositories/")
            ):
                raise ConnectorContentError("Bitbucket source cursor is not valid")
            page = await client.get_page(
                api_path("repositories", f"{{{workspace}}}"), params, next_url=next_url or None
            )
        following = [entry for entry in workspaces if entry > workspace]
        next_cursor = following[0] if following else None
        if page.next_url:
            next_cursor = f"{workspace}|{page.next_url}"
        return SourcePage(
            sources=[
                ExternalSource(
                    provider_source_id=f"{workspace}/{repository}",
                    name=str(entry["full_name"]),
                    source_type="repository",
                    url=f"{SITE}/{entry['full_name']}",
                )
                for entry in page.entries
                if entry.get("full_name") and (repository := plain_uuid(entry.get("uuid")))
            ],
            next_cursor=next_cursor,
        )
