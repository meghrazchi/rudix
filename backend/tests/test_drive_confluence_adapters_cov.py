from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.confluence import adapter as confluence
from app.domains.connectors.providers.google_drive import adapter as drive_adapter
from app.domains.connectors.providers.google_drive import client as drive
from app.domains.connectors.providers.google_drive.adapter import GoogleDriveConnectorAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorRateLimitError,
)

_REAL = httpx.AsyncClient


def _install(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    handler: Callable[[httpx.Request], httpx.Response],
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return _REAL(*args, **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)
    return seen


def test_drive_extension_mapping() -> None:
    assert drive_adapter._mime_to_extension("application/pdf") == ".pdf"
    assert drive_adapter._mime_to_extension("application/octet-stream") == ".bin"


@pytest.mark.asyncio
async def test_drive_download_skips_folders_shortcuts_and_missing_mime() -> None:
    adapter = GoogleDriveConnectorAdapter()
    cred = {"access_token": "t"}
    for mime in (
        None,
        "",
        "application/vnd.google-apps.folder",
        "application/vnd.google-apps.shortcut",
    ):
        assert (
            await adapter.download_file_content(
                provider_item_id="f1", mime_type=mime, decrypted_credential=cred
            )
            is None
        )


@pytest.mark.asyncio
async def test_drive_download_binary_and_native_export(monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        # Who may read the file is asked after its text.
        is_text = "alt" in request.url.params or request.url.path.endswith("/export")
        return httpx.Response(200, content=b"data" if is_text else b"{}")

    seen = _install(monkeypatch, drive, answer)
    adapter = GoogleDriveConnectorAdapter()
    cred = {"access_token": "tok"}

    binary = await adapter.download_file_content(
        provider_item_id="f1", mime_type="application/pdf", decrypted_credential=cred
    )
    assert binary == (b"data", "f1.pdf", "application/pdf")
    assert seen[0].url.path.endswith("/files/f1")
    assert seen[0].url.params["alt"] == "media"
    assert seen[0].headers["authorization"] == "Bearer tok"

    native = await adapter.download_file_content(
        provider_item_id="doc1",
        mime_type="application/vnd.google-apps.document",
        decrypted_credential=cred,
    )
    assert native is not None and native[0] == b"data"
    assert seen[2].url.path.endswith("/files/doc1/export")
    export_mime = seen[2].url.params["mimeType"]
    assert native[2] == export_mime and native[1].startswith("doc1.")


@pytest.mark.asyncio
async def test_drive_download_empty_body_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = GoogleDriveConnectorAdapter()
    cred = {"access_token": "t"}
    _install(monkeypatch, drive, lambda r: httpx.Response(200, content=b""))
    assert (
        await adapter.download_file_content(
            provider_item_id="f", mime_type="text/plain", decrypted_credential=cred
        )
        is None
    )
    _install(monkeypatch, drive, lambda r: httpx.Response(401))
    with pytest.raises(ConnectorAuthError):
        await adapter.download_file_content(
            provider_item_id="f", mime_type="text/plain", decrypted_credential=cred
        )
    _install(monkeypatch, drive, lambda r: httpx.Response(429, headers={"Retry-After": "5"}))
    with pytest.raises(ConnectorRateLimitError) as exc:
        await adapter.download_file_content(
            provider_item_id="f", mime_type="text/plain", decrypted_credential=cred
        )
    assert exc.value.retry_after_seconds == 5


@pytest.mark.asyncio
async def test_drive_list_with_exhausted_queue_returns_empty_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, drive, lambda r: httpx.Response(500))
    page = await GoogleDriveConnectorAdapter().list_items(
        organization_id=str(uuid4()),
        connection_id=str(uuid4()),
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential={"access_token": "t", "folder_ids": []},
        cursor={"changes": "5", "folder_queue": [], "current_folder": None},
        page_size=5,
    )
    assert page.items == [] and page.next_cursor == {
        "changes": "5",
        "drives": {},
        "scope": None,
        "done": True,
    }


# ------------------------------------------------------------------ Confluence helpers


@pytest.mark.asyncio
async def test_confluence_discover_cloud_id(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _install(
        monkeypatch, confluence, lambda r: httpx.Response(200, json=[{"id": 42}, {"id": 7}])
    )
    assert await confluence._discover_cloud_id("tok") == "42"
    assert seen[0].headers["authorization"] == "Bearer tok"

    _install(monkeypatch, confluence, lambda r: httpx.Response(200, json=[]))
    with pytest.raises(ConnectorAuthError, match="No Confluence sites"):
        await confluence._discover_cloud_id("tok")

    _install(monkeypatch, confluence, lambda r: httpx.Response(401))
    with pytest.raises(ConnectorAuthError, match="invalid or expired"):
        await confluence._discover_cloud_id("tok")

    _install(monkeypatch, confluence, lambda r: httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        await confluence._discover_cloud_id("tok")


@pytest.mark.asyncio
async def test_confluence_cloud_id_and_site_url_helpers() -> None:
    assert await confluence._require_cloud_id({"cloud_id": " c1 "}) == "c1"
    with pytest.raises(ConnectorAuthError, match="missing 'cloud_id'"):
        await confluence._require_cloud_id({})
    assert confluence._api_base("c1").endswith("/c1/wiki/rest/api")
    assert (
        confluence._site_url_for_display({"site_url": "https://acme.atlassian.net/ "}, "c1")
        == "https://acme.atlassian.net"
    )
    assert confluence._site_url_for_display({}, "c1").endswith("/ex/confluence/c1")
