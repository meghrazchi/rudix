from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.microsoft_sharepoint_onedrive import files, http, scope
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.sync.errors import SyncStoppedError

GRAPH = "https://graph.microsoft.com/v1.0"
_REAL = httpx.AsyncClient
PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class _Graph:
    """Routes requests by URL path; records every request."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/v1.0")
        route = self.routes.get(path)
        if route is None:
            return httpx.Response(404, json={})
        if callable(route):
            return route(request)
        if isinstance(route, list):
            return route.pop(0) if len(route) > 1 else route[0]
        if isinstance(route, httpx.Response):
            return route
        return httpx.Response(200, json=route)


def _install(monkeypatch: pytest.MonkeyPatch, routes: dict[str, Any]) -> _Graph:
    graph = _Graph(routes)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(graph.handle)
        return _REAL(*args, **kwargs)

    monkeypatch.setattr(http.httpx, "AsyncClient", factory)

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(http.asyncio, "sleep", no_sleep)
    return graph


def _file(item_id: str, name: str = "a.pdf", mime: str = PDF) -> dict[str, Any]:
    return {
        "id": item_id,
        "name": name,
        "size": 10,
        "webUrl": f"https://contoso.sharepoint.com/{name}",
        "file": {"mimeType": mime},
        "parentReference": {"id": "root", "path": "/drives/d1/root:"},
    }


def _ids() -> dict[str, Any]:
    return {
        "organization_id": str(uuid4()),
        "connection_id": str(uuid4()),
        "external_source_id": str(uuid4()),
    }


CRED: dict[str, Any] = {"access_token": "tok", "permission_import_behavior": "none"}

# ------------------------------------------------------------------ pure helpers


def test_split_and_parse_scope() -> None:
    assert scope.split_composite_id(" site : a : b ") == ("site", ["a", "b"])
    with pytest.raises(ValueError, match="blank"):
        scope.split_composite_id(" : ")

    parse = scope.parse_scope
    assert parse("site:s1", {}) == scope.Scope(kind="site", site_id="s1")
    assert parse("drive:d1", {}) == scope.Scope(kind="drive", drive_id="d1")
    assert parse("folder:d1:f1", {}) == scope.Scope(kind="folder", drive_id="d1", folder_id="f1")
    for bad in ("folder:d1", "weird:x", "site"):
        with pytest.raises(ValueError, match="unsupported provider_source_id"):
            parse(bad, {})

    assert parse(None, {"folder_ids": ["folder:d:f"], "drive_ids": ["drive:x"]}) == scope.Scope(
        kind="folder", drive_id="d", folder_id="f"
    )
    assert parse(None, {"drive_ids": ["drive:d"]}) == scope.Scope(kind="drive", drive_id="d")
    assert parse(None, {"site_ids": ["site:s"]}) == scope.Scope(kind="site", site_id="s")
    # The list to choose from offers sites and single libraries side by side.
    assert parse(None, {"site_ids": ["site:s", "drive:d"]}) == scope.Scope(
        kind="many",
        targets=(
            scope.Scope(kind="site", site_id="s"),
            scope.Scope(kind="drive", drive_id="d"),
        ),
    )
    assert parse(None, {}) is None
    for cred, msg in (
        ({"folder_ids": ["drive:d"]}, "folder:<drive_id>:<folder_id>"),
        ({"drive_ids": ["site:s"]}, "drive:<drive_id>"),
        ({"site_ids": ["folder:d:f"]}, "site:<site_id> or drive:<drive_id>"),
    ):
        with pytest.raises(ValueError, match=msg):
            parse(None, cred)


def test_value_helpers() -> None:
    assert scope.normalize_string_list([" a ", "a", "", 3]) == ["a", "3"]
    assert scope.normalize_string_list("nope") == []
    assert files.allowed_file_types({"allowed_file_types": "PDF, .Docx ,"}) == {"pdf", ".docx"}
    assert files.allowed_file_types({"allowed_mime_types": [" Application/PDF "]}) == {PDF}
    assert files.allowed_file_types({"allowed_file_types": 5}) == set()
    assert files.max_file_size_bytes({}) == files.DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024
    assert files.max_file_size_bytes({"max_file_size_mb": "abc"}) == (
        files.DEFAULT_MAX_FILE_SIZE_MB * 1024 * 1024
    )
    assert files.max_file_size_bytes({"max_file_size_mb": 0}) == 1024 * 1024
    assert files.max_file_size_bytes({"max_file_size_mb": 3}) == 3 * 1024 * 1024
    assert files.permission_import_behavior({"permission_import_behavior": " NONE "}) == "none"
    assert files.permission_import_behavior({"permission_import_behavior": "weird"}) == "direct"
    assert files.permission_import_behavior({}) == "direct"
    assert files.file_mime_type({"file": {"mimeType": " TEXT/Plain "}}) == "text/plain"
    assert files.file_mime_type({"mimeType": "x/y"}) == "x/y"
    assert files.file_mime_type({}) is None
    assert files.is_folder({"folder": {"childCount": 1}}) is True and files.is_folder({}) is False
    assert files.is_deleted({"deleted": {}}) is True


def test_type_allowed_uses_mime_extension_and_filename() -> None:
    allowed = {"pdf"}
    assert files.type_allowed(allowed_types=set(), original_mime=None, export_mime=PDF) is True
    assert files.type_allowed(allowed_types=allowed, original_mime=None, export_mime=PDF)
    assert files.type_allowed(
        allowed_types={"docx"}, original_mime=None, export_mime="text/x", filename="Report.DOCX"
    )
    assert not files.type_allowed(
        allowed_types={"xlsx"}, original_mime=DOCX, export_mime=PDF, filename="a.docx"
    )
    assert not files.type_allowed(
        allowed_types={"xlsx"}, original_mime=DOCX, export_mime=PDF, filename="no ending"
    )
    assert files.mime_candidates(None) == set()


def test_raise_for_status_mapping() -> None:
    def resp(code: int, headers: dict[str, str] | None = None) -> httpx.Response:
        return httpx.Response(code, headers=headers, request=httpx.Request("GET", GRAPH))

    http.raise_for_status(resp(200))
    with pytest.raises(ConnectorRateLimitError) as rate:
        http.raise_for_status(resp(429, {"Retry-After": "11"}))
    assert rate.value.retry_after_seconds == 11
    with pytest.raises(ConnectorAuthError, match="401"):
        http.raise_for_status(resp(401))
    with pytest.raises(ConnectorPermissionError, match="403"):
        http.raise_for_status(resp(403))
    with pytest.raises(ConnectorContentError):
        http.raise_for_status(resp(404))
    with pytest.raises(ConnectorProviderUnavailableError, match="503"):
        http.raise_for_status(resp(503))
    with pytest.raises(httpx.HTTPStatusError):
        http.raise_for_status(resp(418))


# ------------------------------------------------------------------ list/delta


@pytest.mark.asyncio
async def test_missing_token_and_empty_scope() -> None:
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    kw: dict[str, Any] = {**_ids(), "provider_source_id": None, "cursor": {}, "page_size": 10}
    with pytest.raises(ConnectorAuthError, match="missing an access token"):
        await adapter.list_items(decrypted_credential={"access_token": " "}, **kw)
    with pytest.raises(ConnectorAuthError):
        await adapter.delta_sync(decrypted_credential={}, **kw)
    # Nothing chosen: a clear reason, not a sync that finds nothing.
    for read in (adapter.list_items, adapter.delta_sync):
        with pytest.raises(SyncStoppedError, match="Choose what to sync first") as stopped:
            await read(decrypted_credential={"access_token": "t"}, **kw)
        assert stopped.value.code == "setup_incomplete"
    assert (
        await adapter.find_gone(
            items=[], provider_source_id=None, decrypted_credential={"access_token": "t"}
        )
        == set()
    )
    with pytest.raises(ConnectorAuthError):
        await adapter.download_file_content(
            provider_item_id="item:d:i", mime_type=None, decrypted_credential={}
        )


@pytest.mark.asyncio
async def test_site_scope_walks_drives_with_cursor_and_skips_deletions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/sites/s1/drives": {"value": [{"id": "d1", "name": "Docs"}, {"id": "d2"}]},
            "/drives/d1/root/delta": {
                "value": [_file("f1"), {"id": "gone", "deleted": {}}, "junk"],
                "@odata.nextLink": f"{GRAPH}/drives/d1/root/delta?token=2",
            },
            "/drives/d2/root/delta": {"value": [_file("f2", "b.pdf")]},
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    kw: dict[str, Any] = {
        **_ids(),
        "provider_source_id": "site:s1",
        "decrypted_credential": CRED,
        "page_size": 5,
    }
    first = await adapter.list_items(cursor={}, **kw)
    assert [i.provider_item_id for i in first.items] == ["item:d1:f1"]
    assert first.has_more is True and first.next_cursor is not None
    assert first.next_cursor["drive_index"] == 0
    assert first.next_cursor["drive_cursor"] == {
        "next_url": f"{GRAPH}/drives/d1/root/delta?token=2"
    }

    # resume: next_url page of drive 1 is also served by the d1 delta route
    graph.routes["/drives/d1/root/delta"] = {"value": [_file("f3", "c.pdf")]}
    second = await adapter.list_items(cursor=first.next_cursor, **kw)
    ids = [i.provider_item_id for i in second.items]
    assert ids == ["item:d1:f3", "item:d2:f2"]
    assert second.has_more is False and second.next_cursor is None
    assert all(item.provider_key == "microsoft-sharepoint-onedrive" for item in second.items)


@pytest.mark.asyncio
async def test_site_scope_page_size_exhaustion_returns_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(
        monkeypatch,
        {
            "/sites/s1/drives": {"value": [{"id": "d1"}, {"id": "d2"}]},
            "/drives/d1/root/delta": {"value": [_file("f1")]},
        },
    )
    page = await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
        cursor={},
        provider_source_id="site:s1",
        decrypted_credential=CRED,
        page_size=1,
        **_ids(),
    )
    assert len(page.items) == 1 and page.has_more is True
    assert page.next_cursor is not None and page.next_cursor["drive_index"] == 1
    assert page.next_cursor["drive_queue"] == ["drive:d1", "drive:d2"]


@pytest.mark.asyncio
async def test_folder_scope_uses_folder_delta_url_and_permissions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d1/items/f9/delta": {"value": [_file("x1")]},
            "/drives/d1/items/x1/permissions": {
                "value": [
                    {"id": "p1", "roles": ["read"], "grantedToV2": {"user": {"id": "u"}}},
                    "junk",
                ]
            },
        },
    )
    page = await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
        cursor={},
        provider_source_id="folder:d1:f9",
        decrypted_credential={"access_token": "t"},
        page_size=999,
        **_ids(),
    )
    assert len(page.items) == 1
    assert page.items[0].permissions["entries"][0]["id"] == "p1"
    assert graph.requests[0].url.params["$top"] == str(http.MAX_PAGE_SIZE)
    assert graph.requests[0].headers["authorization"] == "Bearer t"


@pytest.mark.asyncio
async def test_delta_sync_site_and_folder_scopes(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(
        monkeypatch,
        {
            "/sites/s1/drives": {"value": [{"id": "d1"}, {"id": "d2"}]},
            "/drives/d1/root/delta": {
                "value": [_file("f1"), {"id": "old", "deleted": {}}, {"name": "no-id"}, 5],
                "@odata.nextLink": f"{GRAPH}/drives/d1/root/delta?token=n",
            },
            "/drives/d2/root/delta": {"value": [_file("f2")]},
            "/drives/d1/items/fo/delta": {"value": [_file("g1")]},
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    kw: dict[str, Any] = {**_ids(), "decrypted_credential": CRED, "page_size": 10}
    site = await adapter.delta_sync(cursor={}, provider_source_id="site:s1", **kw)
    assert [(d.provider_item_id, d.is_deleted) for d in site.items] == [
        ("item:d1:f1", False),
        ("item:d1:old", True),
    ]
    assert site.has_more is True and site.next_cursor is not None
    assert site.next_cursor["sites"] == {"drive:d1": "s1", "drive:d2": "s1"}

    folder = await adapter.delta_sync(cursor={}, provider_source_id="folder:d1:fo", **kw)
    assert [d.provider_item_id for d in folder.items] == ["item:d1:g1"]
    assert folder.has_more is False


@pytest.mark.asyncio
async def test_delta_site_rejects_bad_queue_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, {})
    with pytest.raises(ValueError, match="drive:<drive_id>"):
        await MicrosoftSharePointOneDriveConnectorAdapter().delta_sync(
            cursor={"version": 2, "drive_queue": ["folder:x"], "drive_index": 0},
            provider_source_id="site:s1",
            decrypted_credential=CRED,
            page_size=5,
            **_ids(),
        )


# ------------------------------------------------------------------ discovery


@pytest.mark.asyncio
async def test_discovery_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _install(
        monkeypatch,
        {
            "/sites": {
                "value": [
                    {"id": "s1", "displayName": "Eng", "webUrl": "https://x/sites/eng"},
                    "junk",
                ]
            },
            "/sites/s1/drives": {"value": [{"id": "d1", "name": "Docs"}, "junk"]},
            "/me/drives": {"value": [{"id": "me1", "name": "OneDrive"}]},
            "/drives/d1/root/children": {
                "value": [{"id": "fo1", "name": "Folder", "folder": {"childCount": 1}}, _file("f1")]
            },
            "/drives/d1/items/fo1/children": {
                "value": [{"id": "fo2", "folder": {"childCount": 1}}]
            },
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    sites, nxt, more = await adapter.discover_sites(access_token="t", page_size=500)
    assert len(sites) == 1 and nxt is None and more is False
    assert graph.requests[0].url.params["$top"] == str(http.MAX_PAGE_SIZE)

    drives = await adapter.discover_site_drives(access_token="t", site_id="s1")
    assert [d["provider_source_id"] for d in drives] == ["drive:d1"]
    mine = await adapter.discover_my_drives(access_token="t")
    assert [d["provider_source_id"] for d in mine] == ["drive:me1"]

    root = await adapter.discover_drive_children(access_token="t", drive_id="d1")
    assert len(root) == 1 and root[0]["provider_source_id"] == "folder:d1:fo1"
    nested = await adapter.discover_drive_children(access_token="t", drive_id="d1", folder_id="fo1")
    assert len(nested) == 1 and nested[0]["provider_source_id"] == "folder:d1:fo2"


# ------------------------------------------------------------------ download


@pytest.mark.asyncio
async def test_download_skips_unsuitable_items(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d/items/folder": {"id": "folder", "folder": {"childCount": 1}},
            "/drives/d/items/gone": {"id": "gone", "deleted": {}},
            "/drives/d/items/big": {**_file("big"), "size": 5 * 1024 * 1024},
            "/drives/d/items/docx": {**_file("docx", "r.docx", DOCX)},
            "/drives/d/items/empty": _file("empty"),
            "/drives/d/items/empty/content": httpx.Response(200, content=b""),
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()

    async def dl(item_id: str, cred: dict[str, Any] | None = None) -> Any:
        return await adapter.download_file_content(
            provider_item_id=item_id,
            mime_type=None,
            decrypted_credential={"access_token": "t", **(cred or {})},
        )

    assert await dl("notitem:d:x") is None
    assert await dl("item:d") is None
    assert await dl("item:d:folder") is None
    assert await dl("item:d:gone") is None
    assert await dl("item:d:big", {"max_file_size_mb": 1}) is None
    assert await dl("item:d:docx", {"allowed_file_types": ["xlsx"]}) is None
    assert await dl("item:d:empty") is None
    # the oversize/disallowed items never reached the content endpoint
    content_calls = [r.url.path for r in graph.requests if r.url.path.endswith("/content")]
    assert content_calls == ["/v1.0/drives/d/items/empty/content"]


@pytest.mark.asyncio
async def test_download_requests_pdf_conversion_for_office_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d/items/docx": {**_file("docx", "r.docx", DOCX)},
            "/drives/d/items/docx/content": httpx.Response(200, content=b"%PDF-bytes"),
            "/drives/d/items/pdf": _file("pdf", "p.pdf"),
            "/drives/d/items/pdf/content": httpx.Response(200, content=b"%PDF-raw"),
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    cred = {"access_token": "t", "allowed_file_types": ["docx"]}
    out = await adapter.download_file_content(
        provider_item_id="item:d:docx", mime_type=None, decrypted_credential=cred
    )
    assert out == (b"%PDF-bytes", "r.docx.pdf", PDF)
    [content] = [r for r in graph.requests if r.url.path.endswith("/content")]
    assert content.url.params["format"] == "pdf"


@pytest.mark.asyncio
async def test_download_skips_formats_graph_cannot_convert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d/items/img": _file("img", "photo.png", "image/png"),
            "/drives/d/items/img/content": httpx.Response(200, content=b"\x89PNG"),
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    out = await adapter.download_file_content(
        provider_item_id="item:d:img", mime_type=None, decrypted_credential={"access_token": "t"}
    )
    assert out is None
    assert not [r for r in graph.requests if r.url.path.endswith("/content")]


@pytest.mark.asyncio
async def test_download_pdf_is_fetched_without_conversion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d/items/pdf": _file("pdf", "p.pdf"),
            "/drives/d/items/pdf/content": httpx.Response(200, content=b"%PDF-raw"),
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    plain = await adapter.download_file_content(
        provider_item_id="item:d:pdf",
        mime_type=None,
        decrypted_credential={"access_token": "t"},
    )
    assert plain is not None and plain[0] == b"%PDF-raw"
    [content] = [r for r in graph.requests if r.url.path.endswith("/content")]
    assert "format" not in content.url.params
