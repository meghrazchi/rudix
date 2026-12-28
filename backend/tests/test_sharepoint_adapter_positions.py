"""Change positions, several chosen sources, and single files that make trouble."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)
from tests.test_sharepoint_adapter_cov import (
    DOCX,
    GRAPH,
    MicrosoftSharePointOneDriveConnectorAdapter,
    _file,
    _ids,
    _install,
)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _delta(drive: str, *items: Any, place: str = "p1") -> dict[str, Any]:
    link = f"{GRAPH}/drives/{drive}/root/delta?token={place}"
    return {"value": list(items), "@odata.deltaLink": link}


def _call(cursor: dict[str, Any], **chosen: Any) -> dict[str, Any]:
    credential = {"access_token": "tok", "permission_import_behavior": "none", **chosen}
    return {
        **_ids(),
        "provider_source_id": None,
        "decrypted_credential": credential,
        "cursor": cursor,
        "page_size": 10,
    }


async def _full(adapter: Any, **chosen: Any) -> tuple[list[str], dict[str, Any]]:
    """The items of a full pass and the cursor of its last request, which the engine keeps."""
    found: list[str] = []
    cursor: dict[str, Any] = {}
    while True:
        page = await adapter.list_items(**_call(cursor, **chosen))
        found += [item.provider_item_id for item in page.items]
        if not page.has_more:
            return found, cursor
        cursor = page.next_cursor


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "chosen",
    [
        {"drive_ids": ["drive:d1"]},
        {"drive_ids": ["drive:d1", "drive:d2"]},
        {"site_ids": ["site:s1", "site:s2"]},
    ],
)
async def test_delta_starts_where_the_full_pass_ended(
    monkeypatch: pytest.MonkeyPatch, chosen: dict[str, Any]
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/sites/s1/drives": {"value": [{"id": "d1", "name": "One"}]},
            "/sites/s2/drives": {"value": [{"id": "d2", "name": "Two"}]},
            "/drives/d1/root/delta": _delta("d1", _file("f1")),
            "/drives/d2/root/delta": _delta("d2", _file("f2")),
        },
    )
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    found, cursor = await _full(adapter, **chosen)
    drives = ["d1"] if chosen.get("drive_ids") == ["drive:d1"] else ["d1", "d2"]
    assert found == [f"item:{drive}:f{drive[1]}" for drive in drives]

    graph.requests.clear()
    page = await adapter.delta_sync(**_call(cursor, **chosen))
    assert not page.has_more and not page.full_pass_needed
    asked = [request for request in graph.requests if "delta" in request.url.path]
    assert [request.url.params["token"] for request in asked] == ["p1"] * len(drives)


@pytest.mark.asyncio
async def test_several_folders_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(
        monkeypatch,
        {
            "/drives/d1/items/a/delta": _delta("d1", _file("f1")),
            "/drives/d1/items/b/delta": _delta("d1", _file("f2")),
        },
    )
    chosen = {"folder_ids": ["folder:d1:a", "folder:d1:b"]}
    found, _ = await _full(MicrosoftSharePointOneDriveConnectorAdapter(), **chosen)
    assert found == ["item:d1:f1", "item:d1:f2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("before", [["drive:d1"], ["drive:d1", "drive:d2"]])
@pytest.mark.parametrize("after", [["drive:d3"], ["drive:d2", "drive:d3"]])
async def test_another_choice_needs_a_full_pass(
    monkeypatch: pytest.MonkeyPatch, before: list[str], after: list[str]
) -> None:
    _install(monkeypatch, {f"/drives/d{n}/root/delta": _delta(f"d{n}") for n in (1, 2, 3)})
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    _, cursor = await _full(adapter, drive_ids=before)
    page = await adapter.delta_sync(**_call(cursor, drive_ids=after))
    assert page.full_pass_needed


@pytest.mark.asyncio
@pytest.mark.parametrize("drives", [["drive:d1"], ["drive:d1", "drive:d2"]])
async def test_a_forgotten_position_needs_a_full_pass(
    monkeypatch: pytest.MonkeyPatch, drives: list[str]
) -> None:
    routes: dict[str, Any] = {f"/drives/d{n}/root/delta": _delta(f"d{n}") for n in (1, 2)}
    graph = _install(monkeypatch, routes)
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    _, cursor = await _full(adapter, drive_ids=drives)
    graph.routes["/drives/d1/root/delta"] = httpx.Response(410, json={})
    page = await adapter.delta_sync(**_call(cursor, drive_ids=drives))
    assert page.full_pass_needed


@pytest.mark.asyncio
async def test_hidden_permissions_do_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(
        monkeypatch,
        {
            "/drives/d1/root/delta": _delta("d1", _file("f1"), _file("f2")),
            "/drives/d1/items/f1/permissions": httpx.Response(403, json={}),
            "/drives/d1/items/f2/permissions": {"value": ["odd", {"id": "1", "roles": ["read"]}]},
        },
    )
    call = _call({}, drive_ids=["drive:d1"], permission_import_behavior="direct")
    page = await MicrosoftSharePointOneDriveConnectorAdapter().list_items(**call)
    hidden, open_one = page.items
    assert "unreadable" in str(hidden.permissions)
    assert "unreadable" not in str(open_one.permissions)


@pytest.mark.asyncio
async def test_token_goes_to_graph_only(monkeypatch: pytest.MonkeyPatch) -> None:
    graph = _install(monkeypatch, {})
    place = "https://elsewhere.example/v1.0/drives/d1/root/delta?token=x"
    cursor = {"version": 2, "drive_queue": ["drive:d1"], "drive_cursor": {"next_url": place}}
    with pytest.raises(ConnectorContentError, match="another host"):
        await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
            **_call(cursor, drive_ids=["drive:d1"])
        )
    assert graph.requests == []


@pytest.mark.asyncio
async def test_cut_off_answer_is_an_outage(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, {"/drives/d1/root/delta": httpx.Response(200, content=b'{"value": [')})
    with pytest.raises(ConnectorProviderUnavailableError):
        await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
            **_call({}, drive_ids=["drive:d1"])
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "kind", "size", "want"),
    [
        ("Notes.txt", "text/plain", 10, ("Notes.txt", "text/plain", "")),
        ("Notes", "text/plain", 10, ("Notes.txt", "text/plain", "")),
        ("Long.docx", DOCX, 3 << 20, ("Long.docx", DOCX, "")),
        ("Short.docx", DOCX, 10, ("Short.docx.pdf", "application/pdf", "pdf")),
        ("Big.xlsx", XLSX, 3 << 20, None),
    ],
)
async def test_what_is_downloaded(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    kind: str,
    size: int,
    want: tuple[str, str, str] | None,
) -> None:
    graph = _install(
        monkeypatch,
        {
            "/drives/d1/items/f1": {**_file("f1", name, kind), "size": size},
            "/drives/d1/items/f1/content": httpx.Response(200, content=b"bytes"),
        },
    )
    found = await MicrosoftSharePointOneDriveConnectorAdapter().download_file_content(
        provider_item_id="item:d1:f1",
        mime_type=kind,
        decrypted_credential={"access_token": "tok"},
    )
    if want is None:
        assert found is None
        return
    title, stored_kind, conversion = want
    assert found == (b"bytes", title, stored_kind)
    [content] = [r for r in graph.requests if r.url.path.endswith("/content")]
    assert content.url.params.get("format", "") == conversion


@pytest.mark.asyncio
async def test_older_site_position_needs_a_full_pass() -> None:
    cursor = {"drive_queue": ["drive:d1", "drive:d2"], "drive_index": 1, "drive_cursor": {}}
    page = await MicrosoftSharePointOneDriveConnectorAdapter().delta_sync(
        **_call(cursor, site_ids=["site:s1"])
    )
    assert page.full_pass_needed
