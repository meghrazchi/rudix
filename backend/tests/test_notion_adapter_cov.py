from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.notion import adapter as mod
from app.domains.connectors.providers.notion.adapter import NotionConnectorAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API = "https://api.notion.com/v1"
_REAL = httpx.AsyncClient
PAGE_ID = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
DB_ID = "db11db11-db11-db11-db11-db11db11db11"


def _page(page_id: str = PAGE_ID, *, archived: bool = False) -> dict[str, Any]:
    return {
        "object": "page",
        "id": page_id,
        "url": f"https://www.notion.so/{page_id.replace('-', '')}",
        "created_time": "2024-01-01T10:00:00.000Z",
        "last_edited_time": "2024-06-01T12:00:00.000Z",
        "archived": archived,
        "parent": {"type": "workspace", "workspace": True},
        "properties": {
            "title": {"type": "title", "title": [{"plain_text": "Roadmap", "type": "text"}]}
        },
    }


def _database() -> dict[str, Any]:
    return {
        "object": "database",
        "id": DB_ID,
        "url": f"https://www.notion.so/{DB_ID.replace('-', '')}",
        "created_time": "2024-01-01T10:00:00.000Z",
        "last_edited_time": "2024-06-01T12:00:00.000Z",
        "archived": False,
        "parent": {"type": "workspace", "workspace": True},
        "title": [{"plain_text": "Tasks", "type": "text"}],
        "properties": {},
    }


def _comment() -> dict[str, Any]:
    return {
        "object": "comment",
        "id": "c1c1c1c1-c1c1-c1c1-c1c1-c1c1c1c1c1c1",
        "parent": {"type": "page_id", "page_id": PAGE_ID},
        "created_time": "2024-02-01T10:00:00.000Z",
        "last_edited_time": "2024-02-01T10:00:00.000Z",
        "rich_text": [{"plain_text": "Looks good", "type": "text"}],
        "created_by": {"id": "user-1"},
    }


def _install(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return _REAL(*args, **kwargs)

    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(mod.httpx, "AsyncClient", factory)
    monkeypatch.setattr(mod.asyncio, "sleep", no_sleep)
    return seen


def _routes(routes: dict[str, Any]) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/v1")
        route = routes.get(path)
        if route is None:
            return httpx.Response(404, json={})
        if callable(route):
            return route(request)
        if isinstance(route, httpx.Response):
            return route
        return httpx.Response(200, json=route)

    return handler


def _ids() -> dict[str, Any]:
    return {
        "organization_id": str(uuid4()),
        "connection_id": str(uuid4()),
        "external_source_id": None,
        "cursor": {},
        "page_size": 10,
    }


def _cred(**extra: Any) -> dict[str, Any]:
    return {"access_token": "tok", "workspace_id": "ws", **extra}


# ------------------------------------------------------------------ helpers


def test_scope_helpers() -> None:
    assert mod._workspace_id({"workspace_id": " ws "}) == "ws"
    assert mod._workspace_id({}) is None
    assert mod._scoped_page_ids({"page_ids": ["x"]}, "explicit") == ["explicit"]
    assert mod._scoped_page_ids({"page_ids": [" a ", "", 3]}, None) == ["a", "3"]
    assert mod._scoped_page_ids({"page_ids": []}, None) is None
    assert mod._scoped_database_ids({"database_ids": [" d1 ", ""]}) == ["d1"]
    assert mod._scoped_database_ids({}) is None


# ------------------------------------------------------------------ scoped listing


@pytest.mark.asyncio
async def test_scoped_listing_pages_comments_databases_and_skips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _install(
        monkeypatch,
        _routes(
            {
                f"/pages/{PAGE_ID}": _page(),
                "/pages/archived-id": _page("archived-id", archived=True),
                f"/databases/{DB_ID}": _database(),
                "/comments": {"results": [_comment(), "junk"]},
            }
        ),
    )
    page = await NotionConnectorAdapter().list_items(
        provider_source_id=None,
        decrypted_credential=_cred(
            page_ids=[PAGE_ID, "archived-id", "missing-id"],
            database_ids=[DB_ID, "gone-db"],
            include_comments=True,
        ),
        **_ids(),
    )
    titles = [(i.item_type.value, i.title) for i in page.items]
    assert ("cloud_file", "Roadmap") in titles
    assert any(i.title == "Tasks" for i in page.items)
    assert len(page.items) == 3  # page, its comment, database
    assert page.has_more is False and page.next_cursor is None
    comment_calls = [r for r in seen if r.url.path.endswith("/comments")]
    assert len(comment_calls) == 1
    assert comment_calls[0].url.params["block_id"] == PAGE_ID


@pytest.mark.asyncio
async def test_scoped_listing_pages_by_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(
        monkeypatch,
        _routes({f"/pages/{PAGE_ID}": _page(), f"/databases/{DB_ID}": _database()}),
    )
    kwargs = _ids()
    kwargs["page_size"] = 1
    first = await NotionConnectorAdapter().list_items(
        provider_source_id=PAGE_ID,
        decrypted_credential=_cred(database_ids=[DB_ID]),
        **kwargs,
    )
    assert len(first.items) == 1 and first.has_more is True
    assert first.next_cursor == {"page_index": 1, "db_index": 0}

    kwargs["cursor"] = first.next_cursor
    second = await NotionConnectorAdapter().list_items(
        provider_source_id=PAGE_ID, decrypted_credential=_cred(database_ids=[DB_ID]), **kwargs
    )
    assert [i.title for i in second.items] == ["Tasks"] and second.has_more is False


@pytest.mark.asyncio
async def test_comment_fetch_failure_is_non_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(
        monkeypatch,
        _routes(
            {
                f"/pages/{PAGE_ID}": _page(),
                "/comments": httpx.Response(404, json={}),
            }
        ),
    )
    page = await NotionConnectorAdapter().list_items(
        provider_source_id=PAGE_ID, decrypted_credential=_cred(include_comments=True), **_ids()
    )
    assert [i.title for i in page.items] == ["Roadmap"]


# ------------------------------------------------------------------ attachments


@pytest.mark.asyncio
async def test_fetch_attachments_guards_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = NotionConnectorAdapter()
    base = _cred(include_attachments=True)
    assert (
        await adapter.fetch_attachments(provider_item_id=PAGE_ID, decrypted_credential=base) == []
    )
    ctx = {"_organization_id": str(uuid4()), "_connection_id": str(uuid4())}
    bad_ctx = {"_organization_id": "nope", "_connection_id": "nope"}
    assert (
        await adapter.fetch_attachments(
            provider_item_id=PAGE_ID, decrypted_credential={**base, **bad_ctx}
        )
        == []
    )
    off = {**_cred(), **ctx}
    assert await adapter.fetch_attachments(provider_item_id=PAGE_ID, decrypted_credential=off) == []

    _install(monkeypatch, _routes({f"/blocks/{PAGE_ID}/children": httpx.Response(404, json={})}))
    assert (
        await adapter.fetch_attachments(
            provider_item_id=PAGE_ID, decrypted_credential={**base, **ctx}
        )
        == []
    )


# ------------------------------------------------------------------ content rendering


@pytest.mark.asyncio
async def test_render_page_recurses_paginates_and_limits_depth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def root(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("start_cursor") == "next":
            return httpx.Response(
                200, json={"results": [_paragraph("page two")], "has_more": False}
            )
        return httpx.Response(
            200,
            json={
                "results": [
                    {**_paragraph("top"), "id": "parent-block", "has_children": True},
                    "junk",
                ],
                "has_more": True,
                "next_cursor": "next",
            },
        )

    seen = _install(
        monkeypatch,
        _routes(
            {
                f"/blocks/{PAGE_ID}/children": root,
                "/blocks/parent-block/children": {"results": [_paragraph("child text")]},
            }
        ),
    )
    out = await NotionConnectorAdapter().download_file_content(
        provider_item_id=PAGE_ID, mime_type=None, decrypted_credential=_cred()
    )
    assert out is not None
    content, filename, mime = out
    text = content.decode()
    assert "top" in text and "page two" in text and "child text" in text
    assert filename == f"{PAGE_ID}.txt" and mime == "text/plain"
    assert any("parent-block" in str(r.url) for r in seen)


def _paragraph(text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "id": f"b-{text}",
        "type": "paragraph",
        "has_children": False,
        "paragraph": {"rich_text": [{"plain_text": text, "type": "text"}]},
    }


@pytest.mark.asyncio
async def test_render_returns_none_for_empty_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = NotionConnectorAdapter()
    _install(monkeypatch, _routes({f"/blocks/{PAGE_ID}/children": {"results": []}}))
    assert (
        await adapter.download_file_content(
            provider_item_id=PAGE_ID, mime_type=None, decrypted_credential=_cred()
        )
        is None
    )
    blank = {"results": [_paragraph("   ")]}
    _install(monkeypatch, _routes({f"/blocks/{PAGE_ID}/children": blank}))
    assert (
        await adapter.download_file_content(
            provider_item_id=PAGE_ID, mime_type=None, decrypted_credential=_cred()
        )
        is None
    )


# ------------------------------------------------------------------ attachment download


@pytest.mark.asyncio
async def test_download_block_file_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = NotionConnectorAdapter()
    blocks: dict[str, Any] = {
        "/blocks/pdf1": {
            "type": "pdf",
            "pdf": {"file": {"url": "https://files.notion.test/a.pdf"}, "name": "spec"},
        },
        "/blocks/ext1": {
            "type": "file",
            "file": {"external": {"url": "https://cdn.test/x.docx"}, "name": "x.docx"},
        },
        "/blocks/para": _paragraph("hi"),
        "/blocks/badurl": {"type": "file", "file": {"file": {"url": "ftp://nope"}}},
    }
    routes = {
        **blocks,
        "/a.pdf": httpx.Response(200, content=b"%PDF"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "files.notion.test":
            return httpx.Response(200, content=b"%PDF")
        if request.url.host == "cdn.test":
            return httpx.Response(200, content=b"docx-bytes")
        return _routes(routes)(request)

    _install(monkeypatch, handler)

    async def dl(block: str) -> Any:
        return await adapter.download_file_content(
            provider_item_id=f"block:{block}", mime_type=None, decrypted_credential=_cred()
        )

    assert await dl("pdf1") == (b"%PDF", "spec.pdf", "application/pdf")
    assert await dl("ext1") == (b"docx-bytes", "x.docx", "application/octet-stream")
    assert await dl("para") is None
    assert await dl("badurl") is None


@pytest.mark.asyncio
async def test_download_bytes_retry_and_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = NotionConnectorAdapter(max_retries=1)
    state = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        state["n"] += 1
        return httpx.Response(500) if state["n"] == 1 else httpx.Response(200, content=b"ok")

    _install(monkeypatch, flaky)
    assert await adapter._download_bytes("https://cdn.test/f") == b"ok" and state["n"] == 2

    _install(monkeypatch, lambda r: httpx.Response(502))
    with pytest.raises(ConnectorProviderUnavailableError, match="download failed"):
        await adapter._download_bytes("https://cdn.test/f")

    _install(monkeypatch, lambda r: httpx.Response(429, headers={"Retry-After": "17"}))
    with pytest.raises(ConnectorRateLimitError) as exc:
        await adapter._download_bytes("https://cdn.test/f")
    assert exc.value.retry_after_seconds == 17


# ------------------------------------------------------------------ HTTP primitives


@pytest.mark.asyncio
async def test_get_and_post_error_mapping_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = NotionConnectorAdapter(max_retries=1)
    for code, exc in (
        (401, ConnectorAuthError),
        (404, ConnectorContentError),
        (429, ConnectorRateLimitError),
    ):
        calls = {"n": 0}

        def handler(
            request: httpx.Request, code: int = code, calls: dict = calls
        ) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(code)

        _install(monkeypatch, handler)
        with pytest.raises(exc):
            await adapter._get_json(access_token="t", path="/pages/x")
        with pytest.raises(exc):
            await adapter._post_json(access_token="t", path="/search", body={})
        assert calls["n"] == 2  # one attempt per call, no retries

    _install(monkeypatch, lambda r: httpx.Response(503))
    with pytest.raises(ConnectorProviderUnavailableError, match="503"):
        await adapter._get_json(access_token="t", path="/x")
    with pytest.raises(ConnectorProviderUnavailableError, match="503"):
        await adapter._post_json(access_token="t", path="/x", body={})

    _install(monkeypatch, lambda r: httpx.Response(418))
    with pytest.raises(ConnectorProviderUnavailableError, match="GET request failed"):
        await adapter._get_json(access_token="t", path="/x")
    with pytest.raises(ConnectorProviderUnavailableError, match="POST request failed"):
        await adapter._post_json(access_token="t", path="/x", body={})

    _install(monkeypatch, lambda r: httpx.Response(200, json=["list"]))
    with pytest.raises(ConnectorProviderUnavailableError, match="invalid payload"):
        await adapter._get_json(access_token="t", path="/x")
    with pytest.raises(ConnectorProviderUnavailableError, match="invalid payload"):
        await adapter._post_json(access_token="t", path="/x", body={})

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    _install(monkeypatch, timeout)
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter._get_json(access_token="t", path="/x")
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter._post_json(access_token="t", path="/x", body={})


@pytest.mark.asyncio
async def test_headers_and_missing_token() -> None:
    headers = mod._auth_headers("abc")
    assert headers["Authorization"] == "Bearer abc"
    assert headers["Notion-Version"] == mod._NOTION_VERSION
    with pytest.raises(ConnectorAuthError, match="missing an access_token"):
        mod._require_access_token({"access_token": "  "})


# ------------------------------------------------------------------ search cursor and depth


@pytest.mark.asyncio
async def test_search_listing_resumes_from_the_stored_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _install(
        monkeypatch,
        _routes({"/search": {"results": [_page()], "has_more": True, "next_cursor": "after"}}),
    )
    kwargs = _ids()
    kwargs["cursor"] = {"start_cursor": "resume-here"}
    page = await NotionConnectorAdapter().list_items(
        provider_source_id=None, decrypted_credential=_cred(), **kwargs
    )
    assert [i.title for i in page.items] == ["Roadmap"]
    assert page.has_more is True and page.next_cursor == {"start_cursor": "after"}
    import json

    body = json.loads(seen[0].content)
    assert body["start_cursor"] == "resume-here" and body["page_size"] == 10


@pytest.mark.asyncio
async def test_block_collection_stops_beyond_the_depth_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _install(monkeypatch, _routes({}))
    blocks = await NotionConnectorAdapter()._collect_blocks_recursive(
        access_token="t", block_id="b1", current_depth=4, max_depth=3
    )
    assert blocks == [] and seen == []
