"""The GitHub adapter: the connector contract on top of the walker."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.github.access import (
    is_public,
    item_access,
    own_account,
    parse_group_id,
    readers,
)
from app.domains.connectors.providers.github.client import (
    GitHubClient,
    api_path,
    repository_path,
)
from app.domains.connectors.providers.github.files import download_file
from app.domains.connectors.providers.github.normalizer import Repository
from app.domains.connectors.providers.github.settings import GitHubSettings, repository_key
from app.domains.connectors.providers.github.threads import get_issue, load_document
from app.domains.connectors.providers.github.walker import (
    Changes,
    FullPassNeeded,
    Walker,
    is_between_runs,
)
from app.domains.connectors.schemas.access import GroupMembers, ItemAccessMode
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
MAX_INSTALLATION_PAGES = 10


def _utc_now() -> datetime:
    return datetime.now(UTC)


class GitHubAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now

    def _client(self, credential: dict) -> GitHubClient:
        return GitHubClient(str(credential.get("access_token") or ""), transport=self._transport)

    async def _next_page(
        self,
        *,
        organization_id: str,
        provider_source_id: str | None,
        credential: dict,
        cursor: dict,
        page_size: int,
    ) -> Changes:
        settings = GitHubSettings.load(credential, provider_source_id)
        async with self._client(credential) as client:
            walker = Walker(
                client,
                settings,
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
                "GitHub settings changed during the sync; the next sync starts again"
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
        name, separator, detail = rest.partition("#" if kind == "issue" else ":")
        if kind not in {"issue", "file"} or not separator:
            return None
        key = repository_key(name)
        async with self._client(decrypted_credential) as client:
            data = await client.get_repository(key)
            # Whether the people can be listed is not asked again: when they cannot, the listing
            # already said ``unknown``.
            mode = ItemAccessMode.public_in_source if is_public(data) else ItemAccessMode.restricted
            repository = Repository.from_api(key, data, mode)
            access = item_access(repository.access, repository.id, repository.key)
            if kind == "file":
                content = await download_file(client, repository.full_name, detail)
                return Download(content, "file.txt", "text/plain", access)
            if not detail.isdecimal():
                raise ConnectorContentError("GitHub issue number is not valid")
            issue = await get_issue(client, repository, int(detail))
            document = await load_document(client, repository, issue)
        return Download(document.text.encode("utf-8"), "issue.txt", "text/plain", access)

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """Collaborators of each repository: direct, through teams, owners, base permission."""
        groups: list[GroupMembers] = []
        async with self._client(decrypted_credential) as client:
            for group in group_ids:
                parsed = parse_group_id(group)
                if parsed is None:
                    continue
                repository_id, key = parsed
                try:
                    data = await client.get_repository(repository_key(key))
                    repository = Repository.from_api(key, data, ItemAccessMode.unknown)
                    if repository.id != repository_id:
                        # The name belongs to another repository now; its people get nothing.
                        groups.append(GroupMembers(group_id=group))
                        continue
                    people, cut = await client.get_all(
                        repository_path(repository.full_name, "collaborators"),
                        max_pages=MAX_MEMBER_PAGES,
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

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        async with self._client(decrypted_credential) as client:
            return own_account(await client.get_object("/user"))

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Repositories the app is installed on and the signed-in person can read.

        The cursor is ``<installation>:<page>``. ``query`` filters each page by name, so a page
        may be empty although more follow.
        """
        async with self._client(decrypted_credential) as client:
            found, _ = await client.get_all(
                api_path("user", "installations"),
                max_pages=MAX_INSTALLATION_PAGES,
                key="installations",
            )
            installations = sorted(
                entry["id"]
                for entry in found
                if isinstance(entry.get("id"), int) and not entry.get("suspended_at")
            )
            if not installations:
                return SourcePage()
            installation, number = _parse_cursor(cursor) or (installations[0], 1)
            if installation not in installations:
                raise ConnectorContentError("GitHub source cursor is not valid")
            page = await client.get_page(
                api_path("user", "installations", str(installation), "repositories"),
                {"per_page": max(1, min(page_size, 100)), "page": number},
                key="repositories",
            )
        following = [entry for entry in installations if entry > installation]
        next_cursor = None
        if page.has_next:
            next_cursor = f"{installation}:{number + 1}"
        elif following:
            next_cursor = f"{following[0]}:1"
        wanted = (query or "").strip().lower()
        return SourcePage(
            sources=[
                _source(entry)
                for entry in page.entries
                if entry.get("full_name") and wanted in str(entry["full_name"]).lower()
            ],
            next_cursor=next_cursor,
        )


def _parse_cursor(cursor: str | None) -> tuple[int, int] | None:
    if not cursor:
        return None
    installation, _, number = cursor.partition(":")
    if not installation.isdecimal() or not number.isdecimal():
        raise ConnectorContentError("GitHub source cursor is not valid")
    return int(installation), int(number)


def _source(entry: dict[str, Any]) -> ExternalSource:
    name = str(entry["full_name"])
    return ExternalSource(
        provider_source_id=name,
        name=name,
        source_type="repository",
        url=f"https://github.com/{name}",
        metadata={
            "visibility": str(entry.get("visibility") or "unknown"),
            "archived": entry.get("archived") is True,
        },
    )
