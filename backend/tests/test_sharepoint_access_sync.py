"""Changed readers, refused libraries, missing files, and the list to choose from."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.microsoft_sharepoint_onedrive import http, walk
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    MissingItem,
)
from tests.test_sharepoint_access import ANN, BEN, _grant, _who
from tests.test_sharepoint_adapter_cov import _file, _Graph, _install
from tests.test_sharepoint_adapter_positions import _call, _delta, _full

DIRECT = {"permission_import_behavior": "direct"}
CLOSED = httpx.Response(403, json={})
OLD, NEW = "2020-01-01T00:00:00Z", "2099-01-01T00:00:00Z"


def _folder(item_id: str, *, created: str | None = OLD, **more: Any) -> dict[str, Any]:
    above = {"parentReference": {"id": "root"}}
    row = {
        "id": item_id,
        "name": item_id,
        "folder": {"childCount": 1},
        "createdDateTime": created,
        **above,
    }
    return {**row, **more}


def _readers(*users: str) -> dict[str, Any]:
    return {"value": [_grant(_who(user)) for user in users]}


def _library() -> dict[str, Any]:
    """A library with a plain folder and one with fewer readers."""
    rows = (_folder("root", root={}), _folder("plain"), _folder("own"), _file("f1"))
    return {
        "/drives/d1/root/delta": _delta("d1", *rows),
        "/drives/d1/items/root/permissions": _readers(ANN, BEN),
        "/drives/d1/items/plain/permissions": _readers(ANN, BEN),
        "/drives/d1/items/own/permissions": _readers(ANN),
        "/drives/d1/items/f1/permissions": _readers(ANN, BEN),
    }


async def _synced(
    monkeypatch: pytest.MonkeyPatch, chosen: dict[str, Any], routes: dict[str, Any]
) -> tuple[_Graph, MicrosoftSharePointOneDriveConnectorAdapter, dict[str, Any]]:
    graph = _install(monkeypatch, routes)
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    _, cursor = await _full(adapter, **chosen)
    return graph, adapter, cursor


@pytest.mark.parametrize(
    ("changes", "full"),
    [
        ({}, False),
        # Nothing in the list of changes: noticed because the folder is asked about again.
        ({"root": _readers(ANN)}, True),
        ({"own": _readers(BEN)}, True),
        ({"own": CLOSED}, True),
        ({"f1": _readers(ANN)}, False),
    ],
)
async def test_a_folder_with_other_readers_needs_a_full_pass(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any], full: bool
) -> None:
    chosen = {"drive_ids": ["drive:d1"], **DIRECT}
    graph, adapter, cursor = await _synced(monkeypatch, chosen, _library())
    assert cursor["access"]["drive:d1"]["root_id"] == "root"
    assert list(cursor["access"]["drive:d1"]["marks"]) == ["own"]
    graph.routes["/drives/d1/root/delta"] = _delta("d1")
    for item_id, answer in changes.items():
        graph.routes[f"/drives/d1/items/{item_id}/permissions"] = answer
    page = await adapter.delta_sync(**_call(cursor, **chosen))
    assert page.full_pass_needed is full and not page.has_more


@pytest.mark.parametrize(
    ("rows", "full"),
    [
        ([_folder("plain")], True),
        ([_folder("plain", created=None)], True),
        ([_folder("new", created=NEW)], False),
        ([{"id": "own", "deleted": {}}, {"id": "f1", "deleted": {}}], False),
    ],
)
async def test_a_changed_folder_in_the_list_of_changes(
    monkeypatch: pytest.MonkeyPatch, rows: list[Any], full: bool
) -> None:
    chosen = {"drive_ids": ["drive:d1"], **DIRECT}
    graph, adapter, cursor = await _synced(monkeypatch, chosen, _library())
    graph.routes["/drives/d1/root/delta"] = _delta("d1", *rows, place="p2")
    graph.routes["/drives/d1/items/plain/permissions"] = _readers(ANN)
    graph.routes["/drives/d1/items/new/permissions"] = _readers(BEN)
    if "deleted" in rows[0]:
        del graph.routes["/drives/d1/items/own/permissions"]
    page = await adapter.delta_sync(**_call(cursor, **chosen))
    assert page.full_pass_needed is full
    assert len(page.items) == len(rows), "what was read still counts"
    if not full:
        assert page.next_cursor is not None
        marks = page.next_cursor["access"]["drive:d1"]["marks"]
        assert set(marks) == ({"own", "new"} if rows[0]["id"] == "new" else set())


async def test_the_last_word_about_an_item_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = (_file("f1"), {"id": "f1", "deleted": {}})
    _install(monkeypatch, {"/drives/d1/root/delta": _delta("d1", *rows)})
    page = await MicrosoftSharePointOneDriveConnectorAdapter().delta_sync(
        **_call({}, drive_ids=["drive:d1"])
    )
    assert [change.is_deleted for change in page.items] == [False, True]


async def test_a_position_from_before_readers_were_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """The next sync of an old connection reads who can open each file."""
    _install(monkeypatch, _library())
    adapter = MicrosoftSharePointOneDriveConnectorAdapter()
    place = f"{http.GRAPH_BASE}/drives/d1/root/delta?token=p0"
    for old in (
        {"next_url": place, "done": True, "source": "drive:d1"},
        {"drive_queue": ["drive:d1"], "links": {"drive:d1": place}, "done": True},
    ):
        page = await adapter.delta_sync(**_call(old, drive_ids=["drive:d1"]))
        assert page.full_pass_needed
    # A full pass that was cut off by the update starts over.
    middle = {"drive_queue": ["drive:d1"], "drive_index": 0, "drive_cursor": {"next_url": place}}
    full = await adapter.list_items(**_call(middle, drive_ids=["drive:d1"], **DIRECT))
    assert len(full.items) == 4 and all(item.access for item in full.items)


async def test_a_lost_position_needs_a_full_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen = {"drive_ids": ["drive:d1"]}
    graph, adapter, cursor = await _synced(monkeypatch, chosen, _library())
    graph.routes["/drives/d1/root/delta"] = httpx.Response(410, json={})
    # A new library is read from its start, so a lost place there is an error.
    assert (await adapter.delta_sync(**_call(cursor, **chosen))).full_pass_needed
    with pytest.raises(ConnectorContentError):
        await adapter.delta_sync(**_call({}, **chosen))


# ------------------------------------------------------------------ closed libraries


async def test_a_closed_library_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen = {"drive_ids": ["drive:d1", "drive:d2"]}
    routes = {"/drives/d1/root/delta": CLOSED, "/drives/d2/root/delta": _delta("d2", _file("f2"))}
    graph, adapter, cursor = await _synced(monkeypatch, chosen, routes)
    assert cursor["refused"] == ["drive:d1"] and cursor["done"]
    page = await adapter.delta_sync(**_call(cursor, **chosen))
    assert not page.full_pass_needed and page.next_cursor is not None, "still closed: no loop"
    # Opened again: its files arrive without a full pass.
    graph.routes["/drives/d1/root/delta"] = _delta("d1", _file("f1"))
    page = await adapter.delta_sync(**_call(page.next_cursor, **chosen))
    assert "item:d1:f1" in [change.provider_item_id for change in page.items]
    assert page.next_cursor is not None and page.next_cursor["refused"] == []
    # Closed now: a full pass finds out which files are gone.
    graph.routes["/drives/d1/root/delta"] = CLOSED
    page = await adapter.delta_sync(**_call(page.next_cursor, **chosen))
    assert page.full_pass_needed


@pytest.mark.parametrize(
    "chosen",
    [{"drive_ids": ["drive:d1"]}, {"site_ids": ["site:s1"]}],
)
async def test_nothing_is_open_any_more(
    monkeypatch: pytest.MonkeyPatch, chosen: dict[str, Any]
) -> None:
    _install(monkeypatch, {"/drives/d1/root/delta": CLOSED, "/sites/s1/drives": CLOSED})
    with pytest.raises(ConnectorPermissionError, match="any chosen"):
        await MicrosoftSharePointOneDriveConnectorAdapter().list_items(**_call({}, **chosen))


async def test_a_site_without_libraries(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, {"/sites/s1/drives": {"value": []}})
    page = await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
        **_call({}, site_ids=["site:s1"])
    )
    assert page.items == [] and page.next_cursor is None


async def test_one_call_reads_a_limited_number_of_libraries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = [f"d{number}" for number in range(walk.SOURCES_PER_CALL + 1)]
    graph = _install(monkeypatch, {f"/drives/{name}/root/delta": _delta(name) for name in names})
    page = await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
        **_call({}, drive_ids=[f"drive:{name}" for name in names])
    )
    assert page.has_more and len(graph.requests) == walk.SOURCES_PER_CALL


async def test_a_lost_place_in_a_full_pass_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _install(monkeypatch, {"/drives/d1/root/delta": httpx.Response(410, json={})})
    with pytest.raises(ConnectorContentError):
        await MicrosoftSharePointOneDriveConnectorAdapter().list_items(
            **_call({}, drive_ids=["drive:d1"])
        )


# ------------------------------------------------------------------ missing files


def _in(path: str, item_id: str = "f1", **more: Any) -> dict[str, Any]:
    return {**_file(item_id), "parentReference": {"path": path}, **more}


async def _gone(
    monkeypatch: pytest.MonkeyPatch, routes: dict[str, Any], ids: list[str], **chosen: Any
) -> set[str]:
    _install(monkeypatch, routes)
    return await MicrosoftSharePointOneDriveConnectorAdapter().find_gone(
        items=[MissingItem(provider_item_id=item_id, item_type="cloud_file") for item_id in ids],
        provider_source_id=None,
        decrypted_credential={"access_token": "tok", **chosen},
    )


async def test_which_missing_files_are_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    routes = {
        "/drives/d1/items/there": _file("there"),
        "/drives/d1/items/closed": CLOSED,
        "/drives/d1/items/trash": {"id": "trash", "deleted": {}},
        "/drives/d2/items/other": _in("/drives/d2/root:"),
        "/sites/s2/drives": CLOSED,
    }
    ids = [f"item:d1:{name}" for name in ("there", "closed", "trash", "never")]
    ids += ["item:d2:other", "odd:d1"]
    gone = {"item:d1:closed", "item:d1:trash", "item:d1:never"}
    found = await _gone(monkeypatch, routes, ids, site_ids=["drive:d1"])
    assert found == {*gone, "item:d2:other"}
    # A closed site could be the one the other library belongs to.
    found = await _gone(monkeypatch, routes, ids, site_ids=["drive:d1", "site:s2"])
    assert found == gone
    assert await _gone(monkeypatch, routes, ids) == set(), "nothing is chosen"
    routes["/drives/d1/items/there"] = httpx.Response(503)
    with pytest.raises(ConnectorProviderUnavailableError):
        await _gone(monkeypatch, routes, ids, site_ids=["drive:d1"])


async def test_missing_files_of_a_chosen_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    folder = {"id": "a", "name": "My plans", "folder": {}, "parentReference": {"path": "/x/root:"}}
    routes = {
        "/drives/d1/items/a": folder,
        "/drives/d1/items/inside": _in("/x/root:/My%20plans/2026"),
        "/drives/d1/items/beside": _in("/x/root:/My%20plans%202"),
        "/drives/d1/items/unclear": {"id": "unclear", "name": "u"},
    }
    ids = [f"item:d1:{name}" for name in ("a", "inside", "beside", "unclear")]
    chosen = {"folder_ids": ["folder:d1:a"]}
    assert await _gone(monkeypatch, routes, ids, **chosen) == {"item:d1:beside"}
    unclear = {**routes, "/drives/d1/items/a": {"id": "a", "folder": {}}}
    assert await _gone(monkeypatch, unclear, ids, **chosen) == set()
    routes["/drives/d1/items/a"] = CLOSED
    assert await _gone(monkeypatch, routes, ids, **chosen) == set(ids) - {"item:d1:unclear"}


# ------------------------------------------------------------------ the list to choose from


async def _choices(**ask: Any) -> tuple[list[tuple[str, str]], str | None]:
    page = await MicrosoftSharePointOneDriveConnectorAdapter().discover_sources(
        decrypted_credential={"access_token": "tok"}, **ask
    )
    assert all(source.metadata["selectable"] for source in page.sources)
    return [(source.provider_source_id, source.name) for source in page.sources], page.next_cursor


def _site(number: int) -> dict[str, Any]:
    return {"id": f"s{number}", "displayName": f"Site {number}"}


async def test_sites_are_chosen_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    more = f"{http.GRAPH_BASE}/sites?search=a&$skiptoken=t"
    pages = [
        httpx.Response(200, json={"value": [_site(1), _site(2), {}, 5], "@odata.nextLink": more}),
        httpx.Response(200, json={"value": [_site(1), _site(2)], "@odata.nextLink": more}),
        httpx.Response(200, json={"value": [_site(3)]}),
    ]
    graph = _install(
        monkeypatch,
        {
            "/sites": pages,
            "/sites/s1/drives": {"value": [{"id": "d1", "name": "Documents"}, {"id": ""}]},
            "/sites/s2/drives": CLOSED,
            "/sites/s3/drives": {"value": []},
            "/me/drives": {"value": [{"id": "mine", "name": "OneDrive"}]},
        },
    )
    first, cursor = await _choices(page_size=1)
    documents = ("drive:d1", "Site 1 / Documents")
    assert first == [("drive:mine", "OneDrive"), ("site:s1", "Site 1"), documents]
    assert graph.requests[1].url.params["search"] == "*"
    second, cursor = await _choices(page_size=1, cursor=cursor)
    assert second == [], "found, but closed to this account"
    third, cursor = await _choices(page_size=1, cursor=cursor)
    assert (third, cursor) == ([("site:s3", "Site 3")], None)
    assert str(graph.requests[-2].url).endswith("skiptoken=t")


async def test_the_search_goes_to_sharepoint(monkeypatch: pytest.MonkeyPatch) -> None:
    long = f"{http.GRAPH_BASE}/sites?search=x&$skiptoken={'t' * 5000}"
    graph = _install(
        monkeypatch,
        {
            "/sites": {"value": [_site(1)], "@odata.nextLink": long},
            "/sites/s1/drives": {"value": []},
            "/me/drives": {"value": [{"id": "mine", "name": "OneDrive"}]},
        },
    )
    found, cursor = await _choices(query=" Sales ")
    assert found == [("site:s1", "Site 1")] and cursor is None
    assert graph.requests[1].url.params["search"] == "Sales"
    graph.routes["/me/drives"] = CLOSED
    assert (await _choices())[0] == [("site:s1", "Site 1")]


@pytest.mark.parametrize(
    "cursor",
    ["x", "[]", "5", '["https://elsewhere.example/sites?x", 0]', '["", "a"]'],
)
async def test_a_foreign_position_is_refused(monkeypatch: pytest.MonkeyPatch, cursor: str) -> None:
    graph = _install(monkeypatch, {})
    with pytest.raises(ConnectorContentError):
        await _choices(cursor=cursor)
    assert graph.requests == []
