"""Confluence Cloud connector adapter.

Implements the ConnectorProviderAdapter contract using the Confluence Cloud REST API v1
via the Atlassian OAuth 2.0 (3LO) gateway at api.atlassian.com.

Credential dict shape (OAuth2, stored in decrypted_credential):
    {
        "auth_type": "oauth2",
        "access_token": "<token>",
        "refresh_token": "<token>",               # optional
        "cloud_id": "1324a887-45db-...",          # required — set at OAuth callback time
        "site_url": "https://myteam.atlassian.net",  # for human-readable page URLs
        "space_keys": ["SPACE1", "SPACE2"],       # optional – if omitted, all spaces
        "cql_filter": 'label = "docs"',           # optional extra CQL predicate
        "include_comments": true,                 # optional – default False
    }

cloud_id is discovered automatically via the accessible-resources endpoint during the
OAuth callback and stored in credential metadata.  All Confluence API calls go through
https://api.atlassian.com/ex/confluence/{cloud_id}/wiki/rest/api/...

Cursor of a full pass:   {"began", "scope", "cursor", "list": "comments"}
Position for a delta:    {"since": "2024-01-01T00:00:00+00:00", "scope"}
The names are explained in ``search.py``.
"""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

import httpx

from app.domains.connectors.providers.confluence.normalizer import (
    _page_url,
    _storage_html_to_text,
    normalize_attachment,
    normalize_comment,
    normalize_page,
)
from app.domains.connectors.providers.confluence.search import (
    Found,
    raise_for_status,
    read_page,
    scope_of,
    walk,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

_ATLASSIAN_API_BASE = "https://api.atlassian.com/ex/confluence"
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


async def _require_cloud_id(credential: dict[str, Any]) -> str:
    cloud_id = (credential.get("cloud_id") or "").strip()
    if not cloud_id:
        raise ConnectorAuthError(
            "Confluence credential is missing 'cloud_id'. Re-authorize the connection."
        )
    return cloud_id


def _api_base(cloud_id: str) -> str:
    return f"{_ATLASSIAN_API_BASE}/{cloud_id}/wiki/rest/api"


def _site_url_for_display(credential: dict[str, Any], cloud_id: str) -> str:
    """Return a site URL suitable for building human-readable page links."""
    site_url = (credential.get("site_url") or "").strip().rstrip("/")
    if site_url:
        return site_url
    return f"https://api.atlassian.com/ex/confluence/{cloud_id}"


def _bearer_headers(access_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }


def _resolve_space_keys(
    provider_source_id: str | None,
    credential: dict[str, Any],
) -> list[str] | None:
    """Resolve which Confluence space keys to sync.

    Priority: provider_source_id (per-source sync) > credential.space_keys > None (all).
    """
    if provider_source_id:
        return [provider_source_id]
    keys = credential.get("space_keys")
    if isinstance(keys, list) and keys:
        return [str(k).strip() for k in keys if str(k).strip()]
    return None


def _body_of(entry: dict[str, Any]) -> tuple[str, str]:
    body = ((entry.get("body") or {}).get("storage") or {}).get("value")
    return _storage_html_to_text(body), str(entry.get("title") or entry["id"])


class ConfluenceConnectorAdapter(ConnectorProviderAdapter):
    """Confluence Cloud adapter: full sync + delta sync via CQL, optional comments and attachments.

    All API calls use the Atlassian OAuth 2.0 (3LO) gateway:
        https://api.atlassian.com/ex/confluence/{cloud_id}/wiki/rest/api/...
    """

    def __init__(self, *, timeout: float = _DEFAULT_TIMEOUT) -> None:
        self._timeout = timeout
        # Bodies from list_items/delta_sync, so that download_file_content needs no second call.
        # item id -> (body_text, title), per connection: page IDs repeat between sites.
        self._page_body_cache: ScopedMemory[tuple[str, str]] = ScopedMemory()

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
        found = await self._walk(provider_source_id, decrypted_credential, cursor, page_size)
        items = self._normalize(
            found, decrypted_credential, organization_id, connection_id, external_source_id
        )
        return ItemPage(items=items, next_cursor=found.following or found.position, has_more=True)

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
        space_keys = _resolve_space_keys(provider_source_id, decrypted_credential)
        scope = scope_of(
            space_keys,
            decrypted_credential.get("cql_filter"),
            bool(decrypted_credential.get("include_comments", False)),
        )
        since = cursor.get("since")
        # ``start`` marks a cursor from before the search was paged with cursors.
        if not since or "start" in cursor or cursor.get("scope", scope) != scope:
            return DeltaPage(full_pass_needed=True)
        found = await self._walk(
            provider_source_id, decrypted_credential, cursor, page_size, since=str(since)
        )
        items = self._normalize(
            found, decrypted_credential, organization_id, connection_id, external_source_id
        )
        return DeltaPage(
            items=[
                DeltaItem(provider_item_id=item.provider_item_id, is_deleted=False, item=item)
                for item in items
            ],
            next_cursor={**found.following, "since": since} if found.following else found.position,
            has_more=found.following is not None,
        )

    async def _walk(
        self,
        provider_source_id: str | None,
        credential: dict[str, Any],
        cursor: dict[str, Any],
        page_size: int,
        *,
        since: str | None = None,
    ) -> Found:
        cloud_id = await _require_cloud_id(credential)

        async def search(
            cql: str, expand: str, token: str | None, limit: int
        ) -> tuple[list[dict[str, Any]], str | None]:
            return await self._search(credential, cloud_id, cql, expand, token, limit)

        return await walk(
            search,
            cursor=cursor,
            space_keys=_resolve_space_keys(provider_source_id, credential),
            cql_filter=credential.get("cql_filter"),
            include_comments=bool(credential.get("include_comments", False)),
            size=page_size,
            since=since,
        )

    def _normalize(
        self,
        found: Found,
        credential: dict[str, Any],
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
    ) -> list[NormalizedExternalItem]:
        site_url = _site_url_for_display(credential, str(credential.get("cloud_id")))
        shared: dict[str, Any] = {
            "organization_id": UUID(organization_id),
            "connection_id": UUID(connection_id),
            "external_source_id": UUID(external_source_id) if external_source_id else None,
            "sync_version": 1,
        }
        items = []
        for page in found.pages:
            items.append(normalize_page(page, site_url=site_url, **shared))
            self._cache_body(credential, items[-1].provider_item_id, page)
        for comment in found.comments:
            page = comment["container"]
            items.append(
                normalize_comment(
                    comment, page_id=str(page["id"]), page_url=_page_url(site_url, page), **shared
                )
            )
        return items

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
    ) -> tuple[bytes, str, str] | None:
        """Return the body of a page as plain text bytes.

        Prefers the body remembered from list_items/delta_sync; after a restart it is searched
        again, since Confluence Cloud no longer has ``GET /content/{id}``.
        """
        del mime_type
        cached = self._page_body_cache.pop(decrypted_credential, provider_item_id)
        if cached is None:
            cloud_id = await _require_cloud_id(decrypted_credential)
            found, _ = await self._search(
                decrypted_credential, cloud_id, f"id = {provider_item_id}", "body.storage", None, 1
            )
            if not found:
                return None
            cached = _body_of(found[0])
        body_text, title = cached
        if not body_text.strip():
            return None
        return body_text.encode("utf-8"), f"{title[:200]}.txt", "text/plain"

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
