"""Google Drive: the change log, folder scopes, limits, and answers that cannot be used."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.google_drive import client as drive
from app.domains.connectors.providers.google_drive.adapter import GoogleDriveConnectorAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_drive_confluence_adapters_cov import _install

FOLDER = "application/vnd.google-apps.folder"
_FILES = "/drive/v3/files"
_CHANGES = "/drive/v3/changes"
_START = f"{_CHANGES}/startPageToken"


def _file(file_id: str, *parents: str, kind: str = "text/plain", **more: Any) -> dict[str, Any]:
    return {"id": file_id, "name": file_id, "mimeType": kind, "parents": list(parents), **more}


def _change(file: dict[str, Any] | None, file_id: str = "", **more: Any) -> dict[str, Any]:
    change = {"changeType": "file", "fileId": file["id"] if file else file_id, **more}
    return {**change, "file": file} if file else change


def _call(cursor: dict[str, Any], **chosen: Any) -> dict[str, Any]:
    return {
        "organization_id": str(uuid4()),
        "connection_id": str(uuid4()),
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": {"access_token": "tok", **chosen},
        "cursor": cursor,
        "page_size": 10,
    }


def _serve(
    monkeypatch: pytest.MonkeyPatch, answers: dict[str, Any]
) -> tuple[GoogleDriveConnectorAdapter, list[httpx.Request]]:
    def handle(request: httpx.Request) -> httpx.Response:
        answer = answers.get(request.url.path)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Callable):  # type: ignore[arg-type]
            answer = answer(request)
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer) if answer is not None else httpx.Response(404)

    seen = _install(monkeypatch, drive, handle)
    return GoogleDriveConnectorAdapter(), seen


@pytest.mark.asyncio
@pytest.mark.parametrize("cursor", [{}, {"since": "2026-01-01"}, {"changes": "5", "scope": "old"}])
async def test_unusable_position_needs_a_full_pass(cursor: dict[str, Any]) -> None:
    assert (await GoogleDriveConnectorAdapter().delta_sync(**_call(cursor))).full_pass_needed


@pytest.mark.asyncio
async def test_changes_are_read_from_where_the_full_pass_began(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _change(_file("new")),
        _change(_file("bin", trashed=True)),
        _change(None, "gone", removed=True),
        _change(_file("twice")),
        _change(None, "twice", removed=True),
        {"changeType": "drive", "driveId": "d", "removed": False},
        {"changeType": "file"},
    ]
    adapter, seen = _serve(
        monkeypatch,
        {
            _START: {"startPageToken": "7"},
            _FILES: {"files": [_file("a")]},
            _CHANGES: {"changes": rows, "newStartPageToken": "9"},
        },
    )
    full = await adapter.list_items(**_call({}))
    last = await adapter.list_items(**_call(full.next_cursor or {}))
    assert not last.has_more and last.items == []
    delta = await adapter.delta_sync(**_call(full.next_cursor or {}))
    found = {item.provider_item_id: item.is_deleted for item in delta.items}
    assert found == {"new": False, "bin": True, "gone": True, "twice": True}
    assert not delta.has_more
    assert delta.next_cursor == {"changes": "9", "drives": {}, "scope": "2:*"}
    assert seen[-1].url.params["pageToken"] == "7"


@pytest.mark.asyncio
async def test_lost_shared_drive_needs_a_full_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    lost = {"changeType": "drive", "driveId": "d", "removed": True}
    adapter, _ = _serve(monkeypatch, {_CHANGES: {"changes": [lost], "newStartPageToken": "9"}})
    cursor = {"changes": "7", "scope": "2:*+shared"}
    page = await adapter.delta_sync(**_call(cursor, include_shared_drives=True))
    assert page.full_pass_needed


@pytest.mark.asyncio
async def test_changes_in_a_folder_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        _change(_file("direct", "top")),
        _change(_file("below", "middle")),
        _change(_file("elsewhere", "other")),
        _change(_file("hidden", "closed")),
        _change(_file("loose")),
        _change(_file("around", "loop")),
        _change(_file("moved", "top", kind=FOLDER)),
    ]
    adapter, seen = _serve(
        monkeypatch,
        {
            _CHANGES: {"changes": rows, "nextPageToken": "8"},
            f"{_FILES}/root": {"id": "top"},
            f"{_FILES}/middle": {"id": "middle", "parents": ["top"]},
            f"{_FILES}/other": {"id": "other"},
            f"{_FILES}/closed": httpx.Response(403, json={"error": {}}),
            f"{_FILES}/loop": {"id": "loop", "parents": ["loop"]},
            _FILES: {"files": [_file("inside", "moved")]},
        },
    )
    chosen = {"folder_ids": ["root"]}
    page = await adapter.delta_sync(**_call({"changes": "7", "scope": "2:root"}, **chosen))
    kept = [item.provider_item_id for item in page.items if not item.is_deleted]
    assert kept == ["direct", "below", "moved"]
    assert page.has_more
    listed = await adapter.delta_sync(**_call(page.next_cursor or {}, **chosen))
    assert [item.provider_item_id for item in listed.items] == ["inside"]
    [asked] = [request.url.params["q"] for request in seen if request.url.path == _FILES]
    assert asked == "'moved' in parents and trashed = false"
    # The change log itself has another page.
    assert listed.has_more and (listed.next_cursor or {})["changes"] == "8"


@pytest.mark.asyncio
async def test_old_page_token_starts_the_list_again_once(monkeypatch: pytest.MonkeyPatch) -> None:
    def files(request: httpx.Request) -> httpx.Response:
        if "pageToken" in request.url.params:
            return httpx.Response(400, json={"error": {}})
        return httpx.Response(200, json={"files": [_file("a")], "nextPageToken": "t2"})

    adapter, _ = _serve(monkeypatch, {_FILES: files})
    page = await adapter.list_items(**_call({"changes": "7", "scope": "*", "page_token": "old"}))
    assert [item.provider_item_id for item in page.items] == ["a"]
    with pytest.raises(ConnectorContentError):
        await adapter.list_items(**_call(page.next_cursor or {}))


def _error(status: int, reason: str, **headers: str) -> httpx.Response:
    body = {"error": {"errors": [{"reason": reason}]}}
    return httpx.Response(status, json=body, headers=headers)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (_error(403, "userRateLimitExceeded"), ConnectorRateLimitError),
        (_error(403, "insufficientFilePermissions"), ConnectorContentError),
        (_error(403, "insufficientPermissions"), ConnectorAuthError),
        (_error(403, "domainPolicy"), ConnectorPermissionError),
        (httpx.Response(403, content=b"<html>"), ConnectorPermissionError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (httpx.Response(418), ConnectorContentError),
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"files": "?"}), ConnectorProviderUnavailableError),
        (
            httpx.Response(200, json={"files": [], "incompleteSearch": True}),
            ConnectorProviderUnavailableError,
        ),
        (
            httpx.Response(200, json={"files": [], "nextPageToken": "same"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.ConnectError("no route"), ConnectorProviderUnavailableError),
    ],
)
async def test_unusable_file_lists(
    monkeypatch: pytest.MonkeyPatch, answer: Any, error: type[Exception]
) -> None:
    adapter, _ = _serve(monkeypatch, {_FILES: answer})
    with pytest.raises(error):
        await adapter.list_items(**_call({"changes": "7", "page_token": "same"}))


@pytest.mark.asyncio
async def test_missing_change_position(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter, _ = _serve(monkeypatch, {_START: {}, _CHANGES: {"changes": []}})
    with pytest.raises(ConnectorProviderUnavailableError, match="position"):
        await adapter.list_items(**_call({}))
    with pytest.raises(ConnectorProviderUnavailableError, match="position"):
        await adapter.delta_sync(**_call({"changes": "7", "scope": "2:*"}))


@pytest.mark.asyncio
async def test_downloads(monkeypatch: pytest.MonkeyPatch) -> None:
    answer = httpx.Response(200, content=b"12345")

    def file(request: httpx.Request) -> httpx.Response:
        return answer if "alt" in request.url.params else httpx.Response(404)

    answers: dict[str, Any] = {f"{_FILES}/f": file, f"{_FILES}/f/export": answer}
    adapter, seen = _serve(monkeypatch, answers)

    async def download(kind: str) -> Any:
        return await adapter.download_file_content(
            provider_item_id="f", mime_type=kind, decrypted_credential={"access_token": "tok"}
        )

    script = await download("application/vnd.google-apps.script")
    assert script == (b"12345", "f.json", "application/json")
    assert script.access.mode == "unknown"
    assert seen[0].url.params["mimeType"] == "application/vnd.google-apps.script+json"
    assert await download("video/mp4") is None and len(seen) == 2
    await download("application/pdf")
    assert seen[2].url.params["supportsAllDrives"] == "true"
    monkeypatch.setattr(drive, "MAX_DOWNLOAD_BYTES", 4)
    assert await download("application/pdf") is None
    answers[f"{_FILES}/f"] = httpx.ReadTimeout("slow")
    with pytest.raises(ConnectorProviderUnavailableError):
        await download("application/pdf")
