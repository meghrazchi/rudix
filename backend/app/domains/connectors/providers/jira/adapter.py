"""Jira Cloud connector adapter.

Cursors (``v`` 1):

- ``full``: written by an empty first page, so every full pass has one. Holds the query, the
  next page token, ``started_at``, and per project a digest of its permissions.
- ``delta``: the same, while a delta has more pages.
- ``idle``: after a delta; only ``started_at`` and the digests.

A delta reads issues updated since ``started_at`` of the run before. A project whose permission
digest changed is read in full instead, so that every issue gets its new readers. After a change
of the settings the delta asks for a full pass.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.jira.access import (
    Levels,
    issue_access,
    issue_level,
    needs_levels,
    own_account,
)
from app.domains.connectors.providers.jira.client import JiraClient, JiraNotFoundError
from app.domains.connectors.providers.jira.config import (
    SyncSettings,
    approved_sites,
    build_jql,
    chosen_projects,
    jql_time,
    read_settings,
)
from app.domains.connectors.providers.jira.normalizer import (
    ATTACHMENT_PREFIX,
    ISSUE_PREFIX,
    LIST_FIELDS,
    MAX_ATTACHMENT_BYTES,
    ItemContext,
    check_issue,
    file_name,
    file_type,
    issue_text,
    normalize_attachments,
    normalize_issue,
    parse_time,
)
from app.domains.connectors.providers.jira.permissions import (
    GroupMemory,
    PermissionReader,
    ProjectPolicy,
)
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    SourcePage,
)

CURSOR_VERSION = 1
MAX_PAGE_SIZE = 100
# Search results lag behind edits, and clocks differ.
OVERLAP = timedelta(minutes=15)
# The search puts at most this many comments into an issue.
EMBEDDED_COMMENTS = 20


def _now() -> datetime:
    return datetime.now(UTC)


def _fits(cursor: dict[str, Any], settings: SyncSettings) -> bool:
    """Whether the cursor was written by this version and with the settings of today."""
    return cursor.get("v") == CURSOR_VERSION and cursor.get("settings") == settings.digest()


def _next_cursor(cursor: dict[str, Any], token: str) -> dict[str, Any]:
    """The cursor of the next page; an error when Jira sends us round in circles.

    ``mark`` is an earlier token, moved forward at page 1, 2, 4, 8 and so on. A circle of any
    length comes back to it, so no list of all tokens has to be kept.
    """
    digest = hash_text(token)[:16]
    page = int(cursor.get("page", 0)) + 1
    if token == cursor.get("token") or digest == cursor.get("mark"):
        raise ConnectorProviderUnavailableError("Jira repeated a page token.")
    mark = digest if page & (page - 1) == 0 else cursor["mark"]
    return {**cursor, "token": token, "page": page, "mark": mark}


async def _comments(client: JiraClient, issue: dict[str, Any]) -> list[dict[str, Any]]:
    """All comments of an issue; the ones inside the issue when these are complete."""
    block = issue["fields"].get("comment")
    found = block.get("comments") if isinstance(block, dict) else None
    if isinstance(found, list) and len(found) < EMBEDDED_COMMENTS:
        if block.get("total") == len(found):
            return [comment for comment in found if isinstance(comment, dict)]
    return await client.pages(
        f"issue/{issue['id']}/comment", key="comments", size=100, orderBy="created"
    )


class JiraConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._groups = GroupMemory()
        # The rules of a project, for the downloads that follow each other.
        self._rules: ScopedMemory[tuple[ProjectPolicy, Levels]] = ScopedMemory(ttl_seconds=60)

    def _client(self, credential: dict[str, Any], cloud_id: str) -> JiraClient:
        return JiraClient(
            cloud_id, str(credential.get("access_token") or ""), transport=self._transport
        )

    # -- sync -----------------------------------------------------------------------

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
        settings = read_settings(decrypted_credential, provider_source_id)
        async with self._client(decrypted_credential, settings.site.cloud_id) as client:
            reader = PermissionReader(client, decrypted_credential, self._groups)
            if cursor.get("phase") != "full":
                self._groups.start_run(decrypted_credential)
                # The engine keeps the cursor of the last page request, never the first empty
                # one, so what the first delta needs is prepared in a page of its own.
                start = await self._begin(client, reader, settings, phase="full")
                return ItemPage(items=[], next_cursor=start, has_more=True)
            context = _context(organization_id, connection_id, external_source_id, settings)
            items, following = await self._page(
                client, reader, settings, context, cursor, page_size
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
        settings = read_settings(decrypted_credential, provider_source_id)
        if not _fits(cursor, settings):
            return DeltaPage(full_pass_needed=True)
        async with self._client(decrypted_credential, settings.site.cloud_id) as client:
            reader = PermissionReader(client, decrypted_credential, self._groups)
            if cursor.get("phase") != "delta":
                self._groups.start_run(decrypted_credential)
                cursor = await self._begin(client, reader, settings, phase="delta", previous=cursor)
            context = _context(organization_id, connection_id, external_source_id, settings)
            items, following = await self._page(
                client, reader, settings, context, cursor, page_size
            )
        done = {name: cursor[name] for name in ("v", "settings", "started_at", "projects")}
        return DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item) for item in items],
            next_cursor=following or {**done, "phase": "idle"},
            has_more=following is not None,
        )

    async def _begin(
        self,
        client: JiraClient,
        reader: PermissionReader,
        settings: SyncSettings,
        *,
        phase: str,
        previous: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """The cursor of the first page: the query, fixed for the whole run."""
        started_at = _now()
        projects: dict[str, str] = {}
        for key in settings.project_keys:
            project_id = await _project_id(client, key)
            projects[project_id] = await reader.digest(project_id)
        zone = await _time_zone(client)
        oldest = jql_time(started_at - timedelta(days=settings.history_months * 365 // 12), zone)
        windows: dict[str, list[str]] = {}
        for project_id, digest in projects.items():
            since = oldest
            if previous and previous["projects"].get(project_id) == digest:
                since = jql_time(parse_time(previous["started_at"]) - OVERLAP, zone)
            windows.setdefault(since, []).append(project_id)
        return {
            "v": CURSOR_VERSION,
            "phase": phase,
            "settings": settings.digest(),
            "started_at": started_at.isoformat(),
            "projects": projects,
            "jql": build_jql(windows, settings.jql_filter),
        }

    async def _page(
        self,
        client: JiraClient,
        reader: PermissionReader,
        settings: SyncSettings,
        context: ItemContext,
        cursor: dict[str, Any],
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], dict[str, Any] | None]:
        if not _fits(cursor, settings):
            raise ConnectorContentError(
                "The Jira settings changed while a sync was running. Start the sync again."
            )
        issues, token = await client.search(
            jql=cursor["jql"],
            fields=LIST_FIELDS,
            size=max(1, min(page_size, MAX_PAGE_SIZE)),
            token=cursor.get("token"),
        )
        following = _next_cursor(cursor, token) if token else None
        items: list[NormalizedExternalItem] = []
        for issue in issues:
            project_id = str(check_issue(issue)["project"]["id"])
            if project_id not in cursor["projects"]:
                raise ConnectorPermissionError("Jira returned an issue of another project.")
            items += await self._issue_items(client, reader, settings, context, issue)
        return items, following

    async def _issue_items(
        self,
        client: JiraClient,
        reader: PermissionReader,
        settings: SyncSettings,
        context: ItemContext,
        issue: dict[str, Any],
    ) -> list[NormalizedExternalItem]:
        fields = issue["fields"]
        project_id = str(fields["project"]["id"])
        try:
            comments = await _comments(client, issue)
        except JiraNotFoundError:
            return []  # deleted since the search
        policy = await reader.project(project_id)
        levels = await reader.levels(project_id) if needs_levels(fields) else None
        level = issue_level(fields, levels, team_managed=policy.team_managed)
        access = issue_access(settings.site.cloud_id, project_id, policy.audience, level, fields)
        items = [normalize_issue(issue, comments, context=context, access=access)]
        if settings.include_attachments:
            items += normalize_attachments(issue, comments, context=context, access=access)
        return items

    # -- content --------------------------------------------------------------------

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        site, _ = chosen_projects(decrypted_credential)
        issue_id = provider_item_id.removeprefix(ISSUE_PREFIX)
        attachment_id = provider_item_id.removeprefix(ATTACHMENT_PREFIX)
        async with self._client(decrypted_credential, site.cloud_id) as client:
            if issue_id != provider_item_id and issue_id.isdigit():
                issue = await client.get(f"issue/{issue_id}", fields=",".join(LIST_FIELDS))
                check_issue(issue)
                text = issue_text(issue, await _comments(client, issue))
                access = await self._access_now(client, decrypted_credential, site.cloud_id, issue)
                return Download(text.encode(), f"issue-{issue_id}.txt", "text/plain", access)
            mime = file_type({"mimeType": mime_type})
            if attachment_id == provider_item_id or not attachment_id.isdigit() or mime is None:
                return None
            # Without the redirect Jira answers with the file itself, from the same host.
            content = await client.download(
                f"attachment/content/{attachment_id}",
                max_bytes=MAX_ATTACHMENT_BYTES,
                redirect="false",
            )
        # A file never changes at Jira: whoever could open the listed one may have its text.
        return content, file_name(attachment_id, mime), mime

    async def _access_now(
        self, client: JiraClient, credential: dict, cloud_id: str, issue: dict[str, Any]
    ) -> ItemAccess:
        """The readers of an issue at the time its text was read."""
        fields = issue["fields"]
        project_id = str(fields["project"]["id"])
        rules = self._rules.get(credential, project_id)
        if rules is None:
            reader = PermissionReader(client, credential, self._groups)
            rules = await reader.project(project_id), await reader.levels(project_id)
            self._rules.put(credential, project_id, rules)
        policy, levels = rules
        level = issue_level(fields, levels, team_managed=policy.team_managed)
        return issue_access(cloud_id, project_id, policy.audience, level, fields)

    # -- people and sources -----------------------------------------------------------

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        site, _ = chosen_projects(decrypted_credential)
        async with self._client(decrypted_credential, site.cloud_id) as client:
            reader = PermissionReader(client, decrypted_credential, self._groups)
            return await reader.members(group_ids, site.cloud_id)

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        # Asked at the chosen site: an account without access to it is refused there.
        site, _ = chosen_projects(decrypted_credential)
        async with self._client(decrypted_credential, site.cloud_id) as client:
            return own_account(await client.get("myself"))

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Projects of every approved site, one site after the other."""
        sites = approved_sites(decrypted_credential)
        host, _, offset = (cursor or "").partition("/")
        position = next((n for n, site in enumerate(sites) if site.host == host), 0)
        site, start = sites[position], int(offset) if offset.isdigit() else 0
        params: dict[str, Any] = {"query": query.strip()} if query and query.strip() else {}
        async with self._client(decrypted_credential, site.cloud_id) as client:
            try:
                data = await client.get(
                    "project/search",
                    startAt=start,
                    maxResults=max(1, min(page_size, MAX_PAGE_SIZE)),
                    orderBy="key",
                    **params,
                )
            except JiraNotFoundError:
                data = {"values": [], "isLast": True}  # documented answer when none matches
        projects = data.get("values")
        if not isinstance(projects, list) or not isinstance(data.get("isLast"), bool):
            raise ConnectorProviderUnavailableError("Jira left out a needed field of a list.")
        following = None
        if projects and not data["isLast"]:
            following = f"{site.host}/{start + len(projects)}"
        elif position + 1 < len(sites):
            following = f"{sites[position + 1].host}/0"
        suffix = f" - {site.host}" if len(sites) > 1 else ""
        return SourcePage(
            sources=[
                ExternalSource(
                    provider_source_id=f"{site.host}/{project['key']}",
                    name=f"{project.get('name') or project['key']} ({project['key']}){suffix}",
                    source_type="project",
                    url=f"{site.url}/browse/{project['key']}",
                )
                for project in projects
                if isinstance(project, dict) and project.get("key")
            ],
            next_cursor=following,
        )


def _context(
    organization_id: str,
    connection_id: str,
    external_source_id: str | None,
    settings: SyncSettings,
) -> ItemContext:
    return ItemContext(
        organization_id=UUID(organization_id),
        connection_id=UUID(connection_id),
        external_source_id=UUID(external_source_id) if external_source_id else None,
        site_url=settings.site.url,
    )


async def _project_id(client: JiraClient, key: str) -> str:
    try:
        project = await client.get(f"project/{key}")
    except JiraNotFoundError as exc:
        # Going on without it would remove everything that was synced from it.
        raise ConnectorContentError(
            f"The Jira project {key} was not found, or the signed-in person cannot see it."
        ) from exc
    project_id = str(project.get("id") or "")
    if not project_id.isdigit():
        raise ConnectorProviderUnavailableError("Jira left out the id of a project.")
    return project_id


async def _time_zone(client: JiraClient) -> str | None:
    """The zone Jira reads times of a query in: that of the signed-in person."""
    try:
        return str((await client.get("myself")).get("timeZone") or "") or None
    except (ConnectorPermissionError, ConnectorContentError):
        return None
