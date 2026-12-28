"""The GitLab adapter: the connector contract on top of the walker."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.gitlab.access import (
    item_access,
    own_account,
    parse_group_id,
    readers,
)
from app.domains.connectors.providers.gitlab.client import (
    HOST,
    GitLabClient,
    Params,
    api_path,
    project_path,
)
from app.domains.connectors.providers.gitlab.files import download_file
from app.domains.connectors.providers.gitlab.normalizer import (
    ISSUE,
    MERGE_REQUEST,
    thread_access,
    wiki_document,
)
from app.domains.connectors.providers.gitlab.project import read_project
from app.domains.connectors.providers.gitlab.settings import FILES, WIKI, GitLabSettings
from app.domains.connectors.providers.gitlab.threads import get_thread, load_document
from app.domains.connectors.providers.gitlab.walker import (
    Changes,
    FullPassNeeded,
    Walker,
    is_between_runs,
)
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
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
# Below it GitLab hides confidential issues and the code of private projects from the sign-in.
MIN_ACCESS_LEVEL = 20
_ITEM_ID = re.compile(
    r"(?:(?P<thread>issue|merge_request):(?P<home>[0-9]+)[#!](?P<number>[0-9]+)"
    r"|(?P<kind>file|wiki):(?P<project>[0-9]+):(?P<name>.+))",
    re.DOTALL,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class GitLabAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now
        # Many files follow each other, and the free plan allows 100 requests a minute.
        self._file_access: ScopedMemory[ItemAccess] = ScopedMemory(ttl_seconds=60)

    def _client(self, credential: dict) -> GitLabClient:
        return GitLabClient(str(credential.get("access_token") or ""), transport=self._transport)

    async def _next_page(
        self,
        *,
        organization_id: str,
        provider_source_id: str | None,
        credential: dict,
        cursor: dict,
        page_size: int,
    ) -> Changes:
        settings = GitLabSettings.load(credential, provider_source_id)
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
            # Items already seen in this run may no longer be selected: do not go on.
            raise ConnectorContentError(
                "GitLab settings changed during the sync; the next sync starts again"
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
        async with self._client(decrypted_credential) as client:
            if found["kind"] == "file":
                content = await download_file(client, found["project"], found["name"])
                access = await self._access_to_files(client, decrypted_credential, found["project"])
                return Download(content, "file.txt", "text/plain", access)
            project = await read_project(client, found["project"] or found["home"])
            if found["kind"] == "wiki":
                data = await client.get_object(project_path(project.id, "wikis", found["name"]))
                name, document = "wiki.txt", wiki_document(project, data)
                access = item_access(project.modes[WIKI], project.id, WIKI)
            else:
                kind = ISSUE if found["thread"] == ISSUE.name else MERGE_REQUEST
                thread = await get_thread(client, kind, project.id, int(found["number"]))
                name = f"{kind.name}.txt"
                document = await load_document(client, kind, project, thread)
                access = thread_access(kind, project, thread)
        return Download(document.text.encode("utf-8"), name, "text/plain", access)

    async def _access_to_files(
        self, client: GitLabClient, credential: dict, project_id: str
    ) -> ItemAccess:
        access = self._file_access.get(credential, project_id)
        if access is None:
            project = await read_project(client, project_id)
            access = item_access(project.modes[FILES], project.id, FILES)
            self._file_access.put(credential, project_id, access)
        return access

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """Members of each project from a role up: direct, inherited, and of invited groups."""
        groups: list[GroupMembers] = []
        people: dict[str, tuple[list[dict[str, Any]], bool]] = {}
        async with self._client(decrypted_credential) as client:
            for group in group_ids:
                parsed = parse_group_id(group)
                if parsed is None:
                    continue
                project_id, role = parsed
                try:
                    if project_id not in people:
                        people[project_id] = await client.get_all(
                            project_path(project_id, "members", "all"), max_pages=MAX_MEMBER_PAGES
                        )
                except (ConnectorPermissionError, ConnectorContentError):
                    continue
                except TransientTaskError:
                    if groups:  # keep what was read, so a removed person loses access now
                        return groups
                    raise
                members, cut = people[project_id]
                if not cut:
                    groups.append(GroupMembers(group_id=group, members=readers(members, role)))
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
        """Projects in which the signed-in person has at least the Reporter role."""
        params: Params = {
            "membership": "true",
            "min_access_level": MIN_ACCESS_LEVEL,
            "simple": "true",
            "pagination": "keyset",
            "order_by": "id",
            "sort": "asc",
            "per_page": max(1, min(page_size, 100)),
        }
        if cursor:
            if not (cursor.isascii() and cursor.isdigit()):
                raise ConnectorContentError("GitLab source cursor is not valid")
            params["id_after"] = cursor
        if wanted := (query or "").strip():
            params["search"] = wanted
        async with self._client(decrypted_credential) as client:
            page = await client.get_page(api_path("projects"), params)
        return SourcePage(
            sources=[
                ExternalSource(
                    provider_source_id=str(entry["id"]),
                    name=str(entry["path_with_namespace"]),
                    source_type="project",
                    url=f"https://{HOST}/{entry['path_with_namespace']}",
                )
                for entry in page.entries
                if entry.get("id") and entry.get("path_with_namespace")
            ],
            next_cursor=page.next_value("id_after"),
        )
