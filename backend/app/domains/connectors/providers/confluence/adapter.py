"""Confluence Cloud connector adapter.

Implements the ConnectorProviderAdapter contract using the Confluence Cloud REST API v1
via the Atlassian OAuth 2.0 (3LO) gateway at api.atlassian.com.

Credential dict shape (OAuth2, stored in decrypted_credential):
    {
        "auth_type": "oauth2",
        "access_token": "<token>",
        "refresh_token": "<token>",               # optional
        "cloud_id": "1324a887-45db-...",          # required: the first site of the sign-in
        "site_url": "https://myteam.atlassian.net",  # for human-readable page URLs
        "space_keys": ["myteam.atlassian.net/DOC"],  # with the site, or older ones without it
        "cql_filter": 'label = "docs"',           # optional extra CQL predicate
        "include_comments": true,                 # optional – default False
    }

cloud_id is discovered automatically via the accessible-resources endpoint during the
OAuth callback and stored in credential metadata.  All Confluence API calls go through
https://api.atlassian.com/ex/confluence/{cloud_id}/wiki/rest/api/...

Cursor of a full pass:   {"began", "scope", "cursor", "list": "comments", "open"}
Position for a delta:    {"since": "2024-01-01T00:00:00+00:00", "scope", "open"}
The names are explained in ``search.py``. "open" holds the ids of spaces that anybody on the web
can read: when one of them is closed, a delta asks for a full pass.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple, cast
from uuid import UUID

import httpx

from app.domains.connectors.providers.confluence.access import own_account
from app.domains.connectors.providers.confluence.client import (
    API_ROOT,
    SPACES_SCOPE,
    ConfluenceClient,
    raise_for_status,
    scopes_of,
    tells_readers,
)
from app.domains.connectors.providers.confluence.normalizer import (
    _page_url,
    _storage_html_to_text,
    normalize_attachment,
    normalize_comment,
    normalize_page,
)
from app.domains.connectors.providers.confluence.people import RunMemory
from app.domains.connectors.providers.confluence.readers import RESTRICTION_EXPAND, Readers
from app.domains.connectors.providers.confluence.search import (
    PAGE_EXPAND,
    Found,
    read_page,
    scope_of,
    walk,
)
from app.domains.connectors.providers.confluence.sites import (
    Choice,
    _choice,
    _require_cloud_id,
    _resolve_space_keys,
    _site_url_for_display,
    approved_sites,
)
from app.domains.connectors.providers.confluence.sources import source_page
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    SourcePage,
)

_ATLASSIAN_API_BASE = API_ROOT
# Each page needs one more request for what is above it.
_MAX_PAGES_WITH_READERS = 50
_ATTACHMENT_EXPAND = "version"
_DEFAULT_TIMEOUT = 30.0


async def _discover_cloud_id(access_token: str) -> str:
    """Fetch the primary cloud_id from Atlassian's accessible-resources endpoint."""
    url = "https://api.atlassian.com/oauth/token/accessible-resources"
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(url, headers=_bearer_headers(access_token))
    if response.status_code == 401:
        raise ConnectorAuthError(
            "Confluence credential is invalid or expired. Re-authorize the connection."
        )
    response.raise_for_status()
    resources: list[dict] = whole_characters(response.json())
    if not resources:
        raise ConnectorAuthError(
            "No Confluence sites found for this account. "
            "Ensure the token has the required scopes and the account has at least one site."
        )
    return str(resources[0]["id"])


def _api_base(cloud_id: str) -> str:
    return f"{_ATLASSIAN_API_BASE}/{cloud_id}/wiki/rest/api"


def _bearer_headers(access_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }


def _scope(credential: dict[str, Any], choice: Choice) -> str:
    comments = bool(credential.get("include_comments", False))
    readers_of = choice.site.cloud_id if tells_readers(credential) else ""
    scope = scope_of(choice.space_keys, credential.get("cql_filter"), comments, readers_of)
    return f"{scope} at {choice.site.cloud_id}" if choice.names_site else scope


class _Body(NamedTuple):
    text: str
    title: str
    # The number that the metadata of the item has too.
    version: object = None


def _body_of(entry: dict[str, Any]) -> _Body:
    body = ((entry.get("body") or {}).get("storage") or {}).get("value")
    title = str(entry.get("title") or entry["id"])
    return _Body(_storage_html_to_text(body), title, (entry.get("version") or {}).get("number"))


def _with_open(cursor: dict[str, Any], readers: Readers) -> dict[str, Any]:
    return {**cursor, "open": sorted(readers.open_spaces)} if readers.open_spaces else cursor


class ConfluenceConnectorAdapter(ConnectorProviderAdapter):
    """Confluence Cloud adapter: full sync + delta sync via CQL, optional comments and attachments.

    All API calls use the Atlassian OAuth 2.0 (3LO) gateway:
        https://api.atlassian.com/ex/confluence/{cloud_id}/wiki/rest/api/...
    """

    # Which version of a page was listed: a text remembered from an earlier run can be older.
    download_needs_metadata = True

    def __init__(
        self,
        *,
        timeout: float = _DEFAULT_TIMEOUT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout = timeout
        # Only for the calls of ``ConfluenceClient``.
        self._transport = transport
        # Bodies from list_items/delta_sync, so that download_file_content needs no second call.
        # By item id and per connection: page IDs repeat between sites.
        self._page_body_cache: ScopedMemory[_Body] = ScopedMemory()
        self._people = RunMemory()

    def _client(self, credential: dict[str, Any], cloud_id: str) -> ConfluenceClient:
        token = str(credential.get("access_token") or "")
        return ConfluenceClient(cloud_id, token, timeout=self._timeout, transport=self._transport)

    def _readers(
        self, credential: dict[str, Any], cloud_id: str, open_spaces: Sequence[str] = ()
    ) -> Readers:
        async def find(cql: str, expand: str, limit: int) -> list[dict[str, Any]]:
            found, token = await self._search(credential, cloud_id, cql, expand, None, limit)
            while token:
                more, token = await self._search(credential, cloud_id, cql, expand, token, limit)
                found += more
            return found

        return Readers(
            self._client(credential, cloud_id),
            find,
            self._people.of(credential),
            open_spaces=open_spaces,
        )

    # ------------------------------------------------------------------
    # ConnectorProviderAdapter contract
    # ------------------------------------------------------------------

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
        """Full sync: all pages matching the configured CQL, then their comments."""
        if cursor.get("since"):
            # The empty last page: this cursor is where the next delta starts.
            return ItemPage(items=[], next_cursor=None, has_more=False)
        choice = _choice(
            decrypted_credential, await _require_cloud_id(decrypted_credential), provider_source_id
        )
        facts = self._people.go_on(decrypted_credential, cursor.get("began"))
        readers = self._readers(decrypted_credential, choice.site.cloud_id, cursor.get("open", ()))
        found = await self._walk(choice, decrypted_credential, cursor, page_size)
        facts.began = found.position["since"]
        items = await self._normalize(
            found,
            decrypted_credential,
            choice,
            readers,
            organization_id,
            connection_id,
            external_source_id,
        )
        following = _with_open(found.following or found.position, readers)
        return ItemPage(items=items, next_cursor=following, has_more=True)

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
        """Pages and comments modified since the last pass, looked for one day further back."""
        choice = _choice(
            decrypted_credential, await _require_cloud_id(decrypted_credential), provider_source_id
        )
        scope = _scope(decrypted_credential, choice)
        since = cursor.get("since")
        # A position without a scope is from before the readers were read.
        before = scope if not tells_readers(decrypted_credential) else None
        # ``start`` marks a cursor from before the search was paged with cursors.
        if not since or "start" in cursor or cursor.get("scope", before) != scope:
            return DeltaPage(full_pass_needed=True)
        open_spaces = cursor.get("open", [])
        facts = self._people.go_on(decrypted_credential, cursor.get("began"))
        readers = self._readers(decrypted_credential, choice.site.cloud_id, open_spaces)
        if "began" not in cursor and not await readers.still_open(open_spaces):
            return DeltaPage(full_pass_needed=True)
        found = await self._walk(choice, decrypted_credential, cursor, page_size, since=str(since))
        facts.began = found.position["since"]
        items = await self._normalize(
            found,
            decrypted_credential,
            choice,
            readers,
            organization_id,
            connection_id,
            external_source_id,
        )
        following = {**found.following, "since": since} if found.following else found.position
        return DeltaPage(
            items=[
                DeltaItem(provider_item_id=item.provider_item_id, is_deleted=False, item=item)
                for item in items
            ],
            next_cursor=_with_open(following, readers),
            has_more=found.following is not None,
        )

    async def _walk(
        self,
        choice: Choice,
        credential: dict[str, Any],
        cursor: dict[str, Any],
        page_size: int,
        *,
        since: str | None = None,
    ) -> Found:
        async def search(
            cql: str, expand: str, token: str | None, limit: int
        ) -> tuple[list[dict[str, Any]], str | None]:
            return await self._search(credential, choice.site.cloud_id, cql, expand, token, limit)

        with_readers = tells_readers(credential)
        return await walk(
            search,
            cursor=cursor,
            space_keys=choice.space_keys,
            cql_filter=credential.get("cql_filter"),
            include_comments=bool(credential.get("include_comments", False)),
            size=min(page_size, _MAX_PAGES_WITH_READERS) if with_readers else page_size,
            scope=_scope(credential, choice),
            since=since,
            page_expand=f"{PAGE_EXPAND},{RESTRICTION_EXPAND}" if with_readers else PAGE_EXPAND,
        )

    async def _normalize(
        self,
        found: Found,
        credential: dict[str, Any],
        choice: Choice,
        readers: Readers,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
    ) -> list[NormalizedExternalItem]:
        site_url = choice.site.url
        shared: dict[str, Any] = {
            "organization_id": UUID(organization_id),
            "connection_id": UUID(connection_id),
            "external_source_id": UUID(external_source_id) if external_source_id else None,
            "sync_version": 1,
        }
        access: dict[str, ItemAccess] = {}
        if tells_readers(credential):
            listed = await readers.of_pages(found.pages)
            ids = [str(page["id"]) for page in found.pages]
            access = dict(zip(ids, listed, strict=True))
            # Whoever may read a page may read its comments.
            commented = {str(comment["container"]["id"]) for comment in found.comments}
            access |= await readers.of_page_ids(sorted(commented))
        items = []
        for page in found.pages:
            allowed = access.get(str(page["id"]))
            items.append(normalize_page(page, site_url=site_url, access=allowed, **shared))
            self._cache_body(credential, items[-1].provider_item_id, page)
        for comment in found.comments:
            page = comment["container"]
            page_id = str(page["id"])
            url = _page_url(site_url, page)
            items.append(
                normalize_comment(
                    comment, page_id=page_id, page_url=url, access=access.get(page_id), **shared
                )
            )
        return items

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        if not tells_readers(decrypted_credential):
            return []
        cloud_id = await _require_cloud_id(decrypted_credential)
        site = _choice(decrypted_credential, cloud_id, None).site
        return await self._readers(decrypted_credential, site.cloud_id).members(group_ids)

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        # Asked at the site of the connection: an account without access to it is refused there.
        cloud_id = await _require_cloud_id(decrypted_credential)
        site = _choice(decrypted_credential, cloud_id, None).site
        return own_account(await self._client(decrypted_credential, site.cloud_id).own_user())

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Spaces of every approved site, one site after the other."""
        if SPACES_SCOPE not in scopes_of(decrypted_credential):
            raise ConnectorPermissionError(
                "This sign-in is from before spaces could be listed. Connect Confluence again to "
                "choose spaces by name. Until then the connection goes on as before."
            )
        return await source_page(
            approved_sites(decrypted_credential),
            lambda site: self._client(decrypted_credential, site.cloud_id),
            query=query,
            cursor=cursor,
            page_size=page_size,
        )

    async def fetch_attachments(
        self,
        *,
        provider_item_id: str,
        decrypted_credential: dict,
    ) -> list[NormalizedExternalItem]:
        """Fetch attachment items for a Confluence page.

        *provider_item_id* is the page ID (numeric string, e.g. "123456").
        Returns NormalizedExternalItem records for each attachment.
        """
        cloud_id = await _require_cloud_id(decrypted_credential)
        site_url = _site_url_for_display(decrypted_credential, cloud_id)
        access_token = decrypted_credential.get("access_token", "")

        org_id = decrypted_credential.get("_organization_id")
        conn_id = decrypted_credential.get("_connection_id")
        if not org_id or not conn_id:
            return []

        try:
            org_uuid = UUID(org_id)
            conn_uuid = UUID(conn_id)
        except ValueError:
            return []

        attachments = await self._get_page_attachments(
            cloud_id=cloud_id,
            access_token=access_token,
            page_id=provider_item_id,
        )

        return [
            normalize_attachment(
                att,
                page_id=provider_item_id,
                organization_id=org_uuid,
                connection_id=conn_uuid,
                external_source_id=None,
                site_url=site_url,
                sync_version=1,
            )
            for att in attachments
        ]

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        """Return the body of a page as plain text bytes.

        Prefers the body remembered from list_items/delta_sync; after a restart it is searched
        again, since Confluence Cloud no longer has ``GET /content/{id}``.
        """
        del mime_type
        access = None
        cached = self._page_body_cache.pop(decrypted_credential, provider_item_id)
        if cached and metadata is not None and cached.version != metadata.get("version_number"):
            cached = None
        if cached is None:
            cloud_id = await _require_cloud_id(decrypted_credential)
            site = _choice(decrypted_credential, cloud_id, None).site
            found, _ = await self._search(
                decrypted_credential,
                site.cloud_id,
                f"id = {provider_item_id}",
                "body.storage",
                None,
                1,
            )
            if not found:
                return None
            cached = _body_of(found[0])
            # This text is newer than the listing, so it goes only to who may read it now. The
            # readers are read after it: a page is restricted before a secret is written on it.
            if tells_readers(decrypted_credential):
                readers = self._readers(decrypted_credential, site.cloud_id)
                now = await readers.of_page_ids([provider_item_id])
                access = now.get(provider_item_id, ItemAccess.unknown())
        body_text, title, _ = cached
        if not body_text.strip():
            return None
        content, name = body_text.encode("utf-8"), f"{title[:200]}.txt"
        if access is not None:
            return Download(content, name, "text/plain", access)
        return content, name, "text/plain"

    def _cache_body(self, credential: dict[str, Any], item_id: str, entry: dict[str, Any]) -> None:
        self._page_body_cache.put(credential, item_id, _body_of(entry))

    # ------------------------------------------------------------------
    # Private HTTP helpers
    # ------------------------------------------------------------------

    async def _search(
        self,
        credential: dict[str, Any],
        cloud_id: str,
        cql: str,
        expand: str,
        token: str | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of a CQL content search and the cursor of the next one."""
        params: dict[str, str | int] = {"cql": cql, "limit": limit, "expand": expand}
        if token:
            params["cursor"] = token
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(
                    f"{_api_base(cloud_id)}/content/search",
                    params=params,
                    headers=_bearer_headers(str(credential.get("access_token") or "")),
                )
        except httpx.TransportError as exc:
            raise ConnectorProviderUnavailableError(
                f"Confluence could not be reached ({type(exc).__name__})."
            ) from exc
        raise_for_status(response)
        return read_page(response, token)

    async def _get_page_attachments(
        self,
        *,
        cloud_id: str,
        access_token: str,
        page_id: str,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        url = f"{_api_base(cloud_id)}/content/{page_id}/child/attachment"
        params: dict[str, str | int] = {"expand": _ATTACHMENT_EXPAND, "limit": limit}
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(
                url,
                params=params,
                headers=_bearer_headers(access_token),
            )
        raise_for_status(response)
        data = cast(dict[str, Any], whole_characters(response.json()))
        return cast(list[dict[str, Any]], data.get("results", []))


__all__ = ["ConfluenceConnectorAdapter", "_resolve_space_keys"]
