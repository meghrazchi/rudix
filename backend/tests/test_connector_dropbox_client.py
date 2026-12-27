"""Errors, downloads, discovery, settings, and hostile answers."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.dropbox.config import parse_config, require_folders
from app.domains.connectors.providers.dropbox.registration import REGISTRATION
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_contract import setup_problems, shared_state
from tests.test_connector_dropbox_fake import (
    FakeDropbox,
    credential,
    error,
    file,
    folder,
    full_pass,
)

pytestmark = pytest.mark.asyncio

ACCOUNT = "users/get_current_account"
LIMITED = {"error": {"reason": {".tag": "too_many_requests"}, "retry_after": 12}}


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (error("expired_access_token/", 401), ConnectorAuthError),
        (httpx.Response(401, text="no"), ConnectorAuthError),
        (error("missing_scope/", 401), ConnectorPermissionError),
        (error("", 401, **{".tag": "missing_scope"}), ConnectorPermissionError),
        (error("no_access/", 403), ConnectorPermissionError),
        (httpx.Response(400, json=["bad"]), ConnectorPermissionError),
        (httpx.Response(503, text="down"), ConnectorProviderUnavailableError),
        (httpx.Response(422, json={}), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"Location": "https://evil.example.com"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.ConnectTimeout("slow"), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(answer: Any, expected: type[Exception]) -> None:
    fake = FakeDropbox()
    fake.overrides[ACCOUNT] = answer
    with pytest.raises(expected):
        await full_pass(fake.adapter(), credential())
    assert {r.url.host for r in fake.requests} == {"api.dropboxapi.com"}


@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        (httpx.Response(429, headers={"Retry-After": "7"}, json=LIMITED), 7),
        (httpx.Response(429, json=LIMITED), 12),
        (httpx.Response(429, text="slow down"), 60),
    ],
)
async def test_rate_limit_wait(answer: httpx.Response, seconds: int) -> None:
    fake = FakeDropbox()
    fake.overrides[ACCOUNT] = answer
    with pytest.raises(ConnectorRateLimitError) as raised:
        await full_pass(fake.adapter(), credential())
    assert raised.value.retry_after_seconds == seconds


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(200, text="x"), httpx.Response(200, json={})],
)
async def test_unreadable_account_list(answer: httpx.Response) -> None:
    fake = FakeDropbox()
    fake.listings["/docs"] = [
        file("/Docs/a.pdf", "id:a", sharing_info={"parent_shared_folder_id": "s"})
    ]
    fake.folder_members["s"] = {
        "users": [{"access_type": {".tag": "viewer"}, "user": {"account_id": "dbid:a"}}]
    }
    fake.overrides["users/get_account_batch"] = answer
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake.adapter(), credential())


async def test_missing_token() -> None:
    with pytest.raises(ConnectorAuthError):
        await full_pass(FakeDropbox().adapter(), credential(access_token=""))


async def download(fake: FakeDropbox, identifier: str, **config: Any) -> Any:
    return await fake.adapter().download_file_content(
        provider_item_id=identifier,
        mime_type=None,
        decrypted_credential=credential(**config),
    )


async def test_download() -> None:
    fake = FakeDropbox()
    fake.files = {
        "id:a": ("a.pdf", b"%PDF-1"),
        "id:big": ("b.pdf", b"x" * (1024 * 1024 + 1)),
        "id:exe": ("c.exe", b"x"),
    }
    assert await download(fake, "id:a") == (b"%PDF-1", "a.pdf", "application/pdf")
    assert fake.requests[-1].url.host == "content.dropboxapi.com"
    assert await download(fake, "id:big", max_file_size_mb=1) is None
    assert await download(fake, "id:exe") is None
    with pytest.raises(ConnectorContentError):
        await download(fake, "id:missing")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (httpx.ReadTimeout("slow"), ConnectorProviderUnavailableError),
        (httpx.Response(500, text="x"), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"Location": "https://evil.example.com/f"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.Response(429, headers={"Retry-After": "3"}), ConnectorRateLimitError),
    ],
)
async def test_download_errors(answer: Any, expected: type[Exception]) -> None:
    fake = FakeDropbox()
    fake.overrides["files/download"] = answer
    with pytest.raises(expected):
        await download(fake, "id:a")
    assert "evil.example.com" not in {r.url.host for r in fake.requests}


async def test_discover_folders() -> None:
    fake = FakeDropbox()
    fake.listings[""] = {
        "entries": [folder("/Sales Docs", "id:s"), folder("/HR", "id:h"), file("/a.pdf", "id:a")],
        "cursor": "more",
        "has_more": True,
    }
    fake.pages["more"] = [folder("/Legal", "id:l")]
    adapter = fake.adapter()

    page = await adapter.discover_sources(decrypted_credential=credential(folders=[]))
    assert [s.provider_source_id for s in page.sources] == ["id:s", "id:h"]
    assert page.sources[0].url == "https://www.dropbox.com/home/Sales%20Docs"
    assert page.next_cursor == "more"

    page = await adapter.discover_sources(
        decrypted_credential=credential(), query="leg", cursor="more"
    )
    assert [s.name for s in page.sources] == ["Legal"] and page.next_cursor is None


async def test_registration_offers_simple_setup() -> None:
    adapter = FakeDropbox().adapter()
    assert setup_problems(REGISTRATION, adapter) == []
    assert shared_state(adapter) == []
    assert REGISTRATION.source_field == "folders" and REGISTRATION.reports_access
    assert REGISTRATION.oauth is not None
    assert REGISTRATION.oauth.revoke_style == "bearer_post"


@pytest.mark.parametrize("folders", [[], [""], ["/"], None])
async def test_nothing_chosen_never_means_everything(folders: Any) -> None:
    fake = FakeDropbox()
    with pytest.raises(ConnectorPermissionError):
        await full_pass(fake.adapter(), credential(folders=folders))
    assert fake.requests == []


async def test_settings() -> None:
    config = parse_config(
        credential(folders=["Docs/", "/docs/Sub", "id:x", "/Docs2"], max_file_size_mb=1000)
    )
    assert config.folders == ("/docs", "/docs2", "id:x")
    assert config.max_bytes == 100 * 1024 * 1024
    assert config.mime_for("A.TXT") == "text/plain" and config.mime_for(".pdf") is None
    for bad in (
        {"folders": "/Docs"},
        {"file_types": ["exe"]},
        {"file_types": "pdf"},
        {"max_file_size_mb": "many"},
    ):
        with pytest.raises(ConnectorPermissionError):
            parse_config(credential(**bad))
    with pytest.raises(ConnectorPermissionError):
        require_folders(parse_config(credential(folders=[f"/f{n}" for n in range(51)])))
