"""The Asana adapter: the connector contract on top of the walker."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.asana import documents
from app.domains.connectors.providers.asana.access import (
    MEMBERS,
    PUBLIC_PRIVACY,
    TEAM_PRIVACY,
    access_through,
    full_team_members,
    people,
    project_mode,
    project_of_group,
    without_guests,
)
from app.domains.connectors.providers.asana.client import AsanaClient, AsanaNotFoundError, gid_of
from app.domains.connectors.providers.asana.config import AsanaSettings, is_gid
from app.domains.connectors.providers.asana.normalizer import (
    MAX_FILE_BYTES,
    file_mime,
    project_text,
    task_projects,
)
from app.domains.connectors.providers.asana.walker import (
    Changes,
    FullPassNeeded,
    Walker,
    is_between_runs,
)
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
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

MAX_TEAM_PAGES = 100
# With more people than this, the rest does not see public projects.
MAX_PEOPLE_PAGES = 200
MAX_WORKSPACE_PAGES = 5
# Longer texts are read again instead of being kept.
MAX_REMEMBERED_CHARS = 200_000


def _utc_now() -> datetime:
    return datetime.now(UTC)


class AsanaAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._transport = transport
        self._now = now
        # Texts between the listing and the download right after it.
        self._texts: ScopedMemory[str] = ScopedMemory(max_entries=200)

    def _client(self, credential: dict) -> AsanaClient:
        return AsanaClient(str(credential.get("access_token") or ""), transport=self._transport)

    async def _next_page(
        self,
        *,
        organization_id: str,
        provider_source_id: str | None,
        credential: dict,
        cursor: dict,
        page_size: int,
    ) -> Changes:
        settings = AsanaSettings.load(credential, provider_source_id)

        def remember(item_id: str, text: str) -> None:
            if len(text) <= MAX_REMEMBERED_CHARS:
                self._texts.put(credential, item_id, text)
            else:
                self._texts.pop(credential, item_id)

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
        last request: that one then holds what the first delta needs."""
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
                "The Asana settings changed during the sync; the next sync starts again"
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
        kind, _, gid = provider_item_id.partition(":")
        if kind not in {"task", "project", "attachment"} or not is_gid(gid):
            return None
        text = self._texts.pop(decrypted_credential, provider_item_id)
        if text is None:
            async with self._client(decrypted_credential) as client:
                if kind == "attachment":
                    return await _download_attachment(client, gid)
                if kind == "project":
                    project = await documents.get_project(client, gid)
                    access = access_through([gid], {gid: project_mode(project)})
                    text = project_text(project)
                else:
                    task = await documents.get_task(client, gid)
                    # Only narrows what was listed, so projects that were not chosen do no harm.
                    projects = task_projects(task)
                    access = access_through(projects, dict.fromkeys(projects, MEMBERS))
                    text = await documents.load_task_text(client, task)
            return Download(text.encode("utf-8"), f"{kind}.txt", "text/plain", access)
        return text.encode("utf-8"), f"{kind}.txt", "text/plain"

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """People of each project. A project that is gone has none; an unclear one is left out."""
        groups: list[GroupMembers] = []
        workspaces: dict[str, list[AccessPrincipal]] = {}
        async with self._client(decrypted_credential) as client:
            for group in group_ids:
                gid = project_of_group(group)
                if gid is None:
                    continue
                try:
                    members = await _project_members(client, gid, workspaces)
                except AsanaNotFoundError:
                    members = []
                except (ConnectorPermissionError, ConnectorContentError):
                    continue
                except TransientTaskError:
                    if groups:  # keep what was read, so a removed person loses access now
                        return groups
                    raise
                groups.append(GroupMembers(group_id=group, members=tuple(members)))
        return groups

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Projects the signed-in person can open, one workspace after the other.

        The cursor is ``<workspace>:<offset>``. ``query`` filters each page by name, so a page may
        be empty although more follow.
        """
        async with self._client(decrypted_credential) as client:
            found, _ = await client.get_all(
                "/workspaces", fields="name", max_pages=MAX_WORKSPACE_PAGES
            )
            names = {gid_of(entry): str(entry.get("name") or "") for entry in found}
            workspaces = sorted(names)
            if not workspaces:
                return SourcePage()
            workspace, _, offset = (cursor or workspaces[0]).partition(":")
            if workspace not in names:
                raise ConnectorContentError("The place in the list of Asana projects is not valid")
            page = await client.get_page(
                "/projects",
                {"workspace": workspace, "archived": "false"},
                fields="name,permalink_url,privacy_setting",
                limit=max(1, min(page_size, 100)),
                offset=offset or None,
            )
        following = [entry for entry in workspaces if entry > workspace]
        next_cursor = None
        if page.offset is not None:
            next_cursor = f"{workspace}:{page.offset}"
        elif following:
            next_cursor = f"{following[0]}:"
        wanted = (query or "").strip().lower()
        return SourcePage(
            sources=[
                _source(entry, workspace, names[workspace])
                for entry in page.entries
                if wanted in str(entry.get("name") or "").lower()
            ],
            next_cursor=next_cursor,
        )


async def _project_members(
    client: AsanaClient, gid: str, workspaces: dict[str, list[AccessPrincipal]]
) -> list[AccessPrincipal]:
    """Members, and the whole team or organization while the project is open to it.

    Teams added as members are in no answer the read-only scopes allow, so people who come in
    only that way are missing here.
    """
    project = await client.get(
        f"/projects/{gid}", fields="members.email,privacy_setting,team,workspace"
    )
    members = project.get("members")
    if not isinstance(members, list):
        raise ConnectorContentError("Asana sent a project without its members")
    found = people(members)
    if project.get("privacy_setting") == PUBLIC_PRIVACY:
        workspace = gid_of(project.get("workspace"))
        if workspace not in workspaces:
            workspaces[workspace] = await _organization(client, workspace)
        return found + workspaces[workspace]
    if project.get("privacy_setting") != TEAM_PRIVACY or not project.get("team"):
        return found
    try:
        team, _ = await client.get_all(
            f"/teams/{gid_of(project['team'])}/team_memberships",
            fields="is_limited_access,user.email",
            max_pages=MAX_TEAM_PAGES,
        )
    except ConnectorPermissionError:
        return found
    return found + full_team_members(team)


async def _organization(client: AsanaClient, gid: str) -> list[AccessPrincipal]:
    """The people of an organization without its guests; nobody when Asana does not tell them."""
    try:
        workspace = await client.get(f"/workspaces/{gid}", fields="email_domains,is_organization")
        users, _ = await client.get_all(
            "/users", {"workspace": gid}, fields="email", max_pages=MAX_PEOPLE_PAGES
        )
    except ConnectorPermissionError:
        return []
    return without_guests(users, workspace)


async def _download_attachment(client: AsanaClient, gid: str) -> tuple[bytes, str, str]:
    attachment = await client.get(
        f"/attachments/{gid}", fields="download_url,name,resource_subtype,size"
    )
    mime = file_mime(attachment)
    if mime is None:
        raise ConnectorContentError("An Asana file has a type or size that cannot be read")
    content = await client.download(attachment.get("download_url"), max_bytes=MAX_FILE_BYTES)
    return content, str(attachment["name"]).strip(), mime


def _source(entry: dict[str, Any], workspace: str, workspace_name: str) -> ExternalSource:
    gid = gid_of(entry)
    return ExternalSource(
        provider_source_id=gid,
        name=str(entry.get("name") or "").strip() or "Untitled project",
        source_type="project",
        url=f"https://app.asana.com/0/{gid}",
        parent_provider_source_id=workspace,
        metadata={
            "workspace": workspace_name,
            "privacy": str(entry.get("privacy_setting") or "unknown"),
        },
    )
