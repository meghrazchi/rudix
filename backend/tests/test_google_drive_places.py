"""Google Drive: drives and folders to choose from, and one change log per shared drive."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.google_drive.adapter import GoogleDriveConnectorAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup_schema import missing_settings
from tests.test_google_drive_changes import (
    _CHANGES,
    _FILES,
    _START,
    FOLDER,
    _call,
    _change,
    _file,
    _serve,
)

_DRIVES = "/drive/v3/drives"
_FREE = {"driveMembersOnly": False, "domainUsersOnly": False}


def _drive(drive_id: str, name: str = "", **limits: bool) -> dict[str, Any]:
    return {"id": drive_id, "name": name, "restrictions": {**_FREE, **limits}}


async def _sources(adapter: Any, query: str | None = None, cursor: str | None = None) -> Any:
    page = await adapter.discover_sources(
        decrypted_credential={"access_token": "tok"}, query=query, cursor=cursor, page_size=500
    )
    return [(s.provider_source_id, s.name) for s in page.sources], page.next_cursor


@pytest.mark.asyncio
async def test_drives_come_before_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    def drives(request: httpx.Request) -> httpx.Response:
        if "pageToken" in request.url.params:
            return httpx.Response(200, json={"drives": [_drive("d2")]})
        return httpx.Response(200, json={"drives": [_drive("d1", "Sales")], "nextPageToken": "t"})

    folders = [
        {"id": "f1", "name": "Company"},
        {"id": "f2", "name": "Offers", "driveId": "d1"},
        {"id": "f3", "name": "Bills", "driveId": "d1"},
        {"id": "f4", "name": "Closed", "driveId": "d9"},
    ]

    def files(request: httpx.Request) -> httpx.Response:
        more = {} if "pageToken" in request.url.params else {"nextPageToken": "u"}
        return httpx.Response(200, json={"files": folders if more else [], **more})

    answers = {_DRIVES: drives, _FILES: files, f"{_DRIVES}/d1": _drive("d1", "Sales")}
    adapter, seen = _serve(monkeypatch, answers)
    assert await _sources(adapter) == ([("root", "My Drive"), ("d1", "Sales")], "drives:t")
    assert await _sources(adapter, cursor="drives:t") == ([("d2", "d2")], "folders:")
    found = [
        ("f1", "Company"),
        ("f2", "Offers (Sales)"),
        ("f3", "Bills (Sales)"),
        ("f4", "Closed"),
    ]
    assert await _sources(adapter, cursor="folders:") == (found, "folders:u")
    assert await _sources(adapter, cursor="folders:u") == ([], None)
    assert seen[0].url.params["pageSize"] == "100"
    assert "'root' in parents" in seen[2].url.params["q"]


@pytest.mark.asyncio
async def test_a_search_is_text_and_not_a_query(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter, seen = _serve(monkeypatch, {_DRIVES: {"drives": []}, _FILES: {"files": []}})
    text = "  it's \\ or trashed = true "
    assert await _sources(adapter, text) == ([], "folders:")
    await _sources(adapter, text, "folders:")
    quoted = "name contains 'it\\'s \\\\ or trashed = true'"
    assert seen[0].url.params["q"] == quoted
    assert seen[1].url.params["q"].startswith(f"{quoted} and mimeType")
    assert (await _sources(adapter, "my dr"))[0] == [("root", "My Drive")]


@pytest.mark.asyncio
@pytest.mark.parametrize("folder", ["a' or 'b' in parents", "../about", ""])
async def test_a_chosen_id_is_checked(folder: str) -> None:
    adapter = GoogleDriveConnectorAdapter()
    if not folder:
        page = await adapter.delta_sync(**_call({}, folder_ids=[" "]))
        assert page.full_pass_needed
        return
    with pytest.raises(ConnectorPermissionError, match="Choose again"):
        await adapter.list_items(**_call({}, folder_ids=[folder]))


def _start(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, json={"startPageToken": f"s-{request.url.params.get('driveId', 'me')}"}
    )


@pytest.mark.asyncio
async def test_a_first_pass_over_chosen_places(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter, seen = _serve(
        monkeypatch,
        {
            _START: _start,
            f"{_FILES}/root": {"id": "top"},
            f"{_FILES}/d1": {"id": "d1"},
            f"{_FILES}/f1": {"id": "f1", "parents": ["d1"], "driveId": "d1"},
            f"{_FILES}/f2": {"id": "f2", "parents": ["x"], "driveId": "d2"},
            f"{_DRIVES}/d1": _drive("d1", driveMembersOnly=True),
            _FILES: {"files": []},
        },
    )
    places = ["root", "d1", "f1", "f2", "gone"]
    page = await adapter.list_items(**_call({}, folder_ids=places))
    cursor = page.next_cursor or {}
    assert cursor["changes"] == "s-me"
    # No member of d2: the log of the account has to do.
    assert cursor["drives"] == {"d1": ["s-d1", "members"]}
    assert cursor["folder_queue"] == ["d1", "f1", "f2"]
    listed = [r.url.params["q"] for r in seen if r.url.path == _FILES]
    assert listed == ["'root' in parents and trashed = false"]


@pytest.mark.asyncio
async def test_no_chosen_place_can_be_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing is listed then, so nothing is taken for deleted either."""
    adapter, _ = _serve(monkeypatch, {_START: _start})
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await adapter.list_items(**_call({}, folder_ids=["gone"]))


@pytest.mark.asyncio
async def test_all_shared_drives_are_looked_up_page_by_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def drives(request: httpx.Request) -> httpx.Response:
        if "pageToken" in request.url.params:
            return httpx.Response(200, json={"drives": [_drive("d2"), _drive("closed")]})
        return httpx.Response(200, json={"drives": [_drive("d1")], "nextPageToken": "t"})

    def start(request: httpx.Request) -> httpx.Response:
        closed = request.url.params.get("driveId") == "closed"
        return httpx.Response(403, json={"error": {}}) if closed else _start(request)

    single = {f"{_DRIVES}/{name}": _drive(name) for name in ("d1", "d2")}
    answers = {_START: start, _DRIVES: drives, _FILES: {"files": []}, **single}
    adapter, _ = _serve(monkeypatch, answers)
    page, cursor = None, {}
    for _ in range(3):
        page = await adapter.list_items(**_call(cursor, include_shared_drives=True))
        cursor = page.next_cursor or {}
    assert cursor["drives"] == {"d1": ["s-d1", ""], "d2": ["s-d2", ""]}
    assert cursor["done"]


_SCOPE = "2:d1"


async def _delta(adapter: Any, cursor: dict[str, Any], **chosen: Any) -> Any:
    chosen = chosen or {"folder_ids": ["d1"]}
    state = {"changes": "7", "scope": _SCOPE, "drives": {"d1": ["5", ""]}, **cursor}
    return await adapter.delta_sync(**_call(state, **chosen))


@pytest.mark.asyncio
async def test_each_log_is_read_in_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    def changes(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if "driveId" not in params:
            return httpx.Response(200, json={"changes": [], "newStartPageToken": "8"})
        assert params["includeItemsFromAllDrives"] == "true"
        if params["pageToken"] == "5":
            row = _change(_file("a", "d1", driveId="d1"))
            return httpx.Response(200, json={"changes": [row], "nextPageToken": "6"})
        rows = [_change(None, "b", removed=True), _change(_file("d1"))]
        return httpx.Response(200, json={"changes": rows, "newStartPageToken": "9"})

    adapter, _ = _serve(monkeypatch, {_CHANGES: changes})
    held = {"changes": "7", "scope": _SCOPE, "drives": {"d1": ["5", ""]}}
    page = await _delta(adapter, held)
    assert held["drives"] == {"d1": ["5", ""]}, "a page that fails is read again from here"
    assert [item.provider_item_id for item in page.items] == ["a"]
    assert page.has_more
    page = await _delta(adapter, page.next_cursor)
    assert [(item.provider_item_id, item.is_deleted) for item in page.items] == [("b", True)]
    assert page.next_cursor == {"changes": "8", "drives": {"d1": ["9", ""]}, "scope": _SCOPE}


@pytest.mark.asyncio
@pytest.mark.parametrize("log", ["", "d1"])
@pytest.mark.parametrize("status", [400, 403])
async def test_a_log_that_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, log: str, status: int
) -> None:
    def changes(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("driveId", "") == log:
            return httpx.Response(status, json={"error": {}})
        return httpx.Response(200, json={"changes": [], "newStartPageToken": "8"})

    adapter, _ = _serve(monkeypatch, {_CHANGES: changes})
    if not log and status == 403:
        with pytest.raises(ConnectorPermissionError):
            await _delta(adapter, {})
    else:
        assert (await _delta(adapter, {})).full_pass_needed


def _about(drive: dict[str, Any] | None, drive_id: str = "d1") -> dict[str, Any]:
    row = {"changeType": "drive", "driveId": drive_id, "removed": drive is None}
    return {**row, "drive": drive} if drive else row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("log", "row", "all_drives", "full"),
    [
        ("d1", _about(_drive("d1", "New name")), False, False),
        ("d1", _about(_drive("d1", domainUsersOnly=True)), False, True),
        ("d1", _about(None), False, True),
        # The log of the account tells of drives too.
        ("", _about(None), False, True),
        ("", _about(None, "other"), False, False),
        ("", _about(_drive("other"), "other"), False, False),
        ("", _about(_drive("other"), "other"), True, True),
        ("", _about(_drive("d1")), True, False),
    ],
)
async def test_changes_of_a_drive_itself(
    monkeypatch: pytest.MonkeyPatch, log: str, row: dict[str, Any], all_drives: bool, full: bool
) -> None:
    def changes(request: httpx.Request) -> httpx.Response:
        rows = [row] if request.url.params.get("driveId", "") == log else []
        return httpx.Response(200, json={"changes": rows, "newStartPageToken": "8"})

    adapter, _ = _serve(monkeypatch, {_CHANGES: changes})
    chosen = {"include_shared_drives": True} if all_drives else {}
    cursor = {"scope": "2:*+shared"} if all_drives else {}
    assert (await _delta(adapter, cursor, **chosen)).full_pass_needed is full


@pytest.mark.asyncio
async def test_new_sharing_of_a_my_drive_folder_is_listed_without_a_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _change(_file("mine", "top", kind=FOLDER)),
        _change(_file("below", "mine", kind=FOLDER)),
        _change(_file("theirs", "d1", kind=FOLDER, driveId="d1")),
    ]
    adapter, _ = _serve(monkeypatch, {_CHANGES: {"changes": rows, "newStartPageToken": "8"}})
    cursor = {"scope": "2:*", "drives": {}}
    page = await _delta(adapter, cursor, include_shared_drives=False)
    deleted = {item.provider_item_id for item in page.items if item.is_deleted}
    assert deleted == {"theirs"}
    assert (page.next_cursor or {})["folder_queue"] == ["mine"]


@pytest.mark.asyncio
async def test_a_folder_that_is_gone_does_not_stop_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def files(request: httpx.Request) -> httpx.Response:
        if "'gone'" in request.url.params["q"]:
            return httpx.Response(404)
        return httpx.Response(200, json={"files": [_file("a")]})

    adapter, _ = _serve(monkeypatch, {_FILES: files})
    cursor = {"changes": "7", "drives": {}, "folder_queue": ["gone", "there"]}
    page = await adapter.list_items(**_call(cursor, folder_ids=["gone", "there"]))
    assert page.items == []
    page = await adapter.list_items(**_call(page.next_cursor or {}, folder_ids=["gone", "there"]))
    assert [item.provider_item_id for item in page.items] == ["a"]


@pytest.mark.asyncio
async def test_a_file_that_left_a_log_but_can_be_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_change(_file("a", "d1", driveId="d1"), removed=True), _change({**_file("b")})]
    rows[1]["file"] = {"name": "no id"}
    adapter, _ = _serve(monkeypatch, {_CHANGES: {"changes": rows, "newStartPageToken": "8"}})
    page = await _delta(adapter, {"drives": {}})
    assert [(item.provider_item_id, item.is_deleted) for item in page.items] == [
        ("b", True),
        ("a", False),
    ]


@pytest.mark.asyncio
async def test_many_quiet_logs_take_more_than_one_call(monkeypatch: pytest.MonkeyPatch) -> None:
    quiet = {"changes": [], "newStartPageToken": "8"}
    adapter, seen = _serve(monkeypatch, {_CHANGES: quiet})
    drives = {f"d{number}": ["5", ""] for number in range(30)}
    page = await _delta(adapter, {"drives": drives})
    assert page.has_more and len(seen) == 20
    page = await _delta(adapter, page.next_cursor)
    assert not page.has_more and len(seen) == 31


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("row", "queue"),
    [
        # The chosen folder itself, and one above it: everything below is listed again.
        (_change(_file("chosen", "above", kind=FOLDER)), ["chosen"]),
        (_change(_file("above", "top", kind=FOLDER)), ["chosen"]),
        (_change(_file("other", "top", kind=FOLDER)), ["other"]),
        (_change(_file("other", "top")), []),
        # Gone or in the trash: only a full pass finds what was in it.
        (_change(None, "chosen", removed=True), None),
        (_change(_file("above", "top", kind=FOLDER, trashed=True)), None),
        (_change(_file("inner", "chosen", kind=FOLDER, trashed=True)), None),
        (_change(_file("other", "top", kind=FOLDER, trashed=True)), []),
    ],
)
async def test_folders_that_change(
    monkeypatch: pytest.MonkeyPatch, row: dict[str, Any], queue: list[str] | None
) -> None:
    places = {"chosen": ["above"], "above": ["top"], "top": []}
    answers: dict[str, Any] = {
        f"{_FILES}/{name}": {"id": name, "parents": parents} for name, parents in places.items()
    }
    answers[_CHANGES] = {"changes": [row], "newStartPageToken": "8"}
    adapter, _ = _serve(monkeypatch, answers)
    cursor = {"scope": "2:chosen", "drives": {}}
    page = await _delta(adapter, cursor, folder_ids=["chosen"])
    assert page.full_pass_needed is (queue is None)
    if queue is not None:
        assert (page.next_cursor or {}).get("folder_queue", []) == queue


@pytest.mark.asyncio
async def test_files_of_a_folder_that_left_are_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        _FILES: {"files": [_file("a", "other"), _file("deeper", "other", kind=FOLDER)]},
        f"{_FILES}/other": {"id": "other", "parents": ["top"]},
        f"{_FILES}/top": {"id": "top"},
    }
    adapter, _ = _serve(monkeypatch, answers)
    cursor = {"scope": "2:chosen", "drives": {}, "todo": [], "folder_queue": ["other"]}
    page = await _delta(adapter, cursor, folder_ids=["chosen"])
    assert [(item.provider_item_id, item.is_deleted) for item in page.items] == [
        ("a", True),
        ("deeper", True),
    ]
    assert (page.next_cursor or {})["folder_queue"] == ["deeper"]


@pytest.mark.asyncio
async def test_folders_that_contain_each_other(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {
        _CHANGES: {"changes": [_change(_file("x", "loop", kind=FOLDER))], "newStartPageToken": "8"},
        f"{_FILES}/loop": {"id": "loop", "parents": ["loop"]},
        f"{_FILES}/chosen": {"id": "chosen", "parents": ["loop"]},
    }
    adapter, _ = _serve(monkeypatch, answers)
    page = await _delta(adapter, {"scope": "2:chosen", "drives": {}}, folder_ids=["chosen"])
    assert [item.is_deleted for item in page.items] == [True]


def test_only_a_new_connection_has_to_choose() -> None:
    registration = default_provider_registry.require("google_drive")
    assert missing_settings(registration, {}) == []
    assert missing_settings(registration, {}, is_new=True) == ["folder_ids"]
    assert missing_settings(registration, {"folder_ids": ["a"]}, is_new=True) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("chosen", [{"folder_ids": ["d1"]}, {"include_shared_drives": True}])
async def test_restrictions_that_change_while_a_pass_begins(
    monkeypatch: pytest.MonkeyPatch, chosen: dict[str, Any]
) -> None:
    """What was changed before the position of the log is not in the log any more."""
    drive = _drive("d1")

    def start(request: httpx.Request) -> httpx.Response:
        if "driveId" in request.url.params:
            drive["restrictions"]["driveMembersOnly"] = True
        return httpx.Response(200, json={"startPageToken": "1"})

    answers = {
        _START: start,
        _DRIVES: lambda _: httpx.Response(200, json={"drives": [drive]}),
        f"{_DRIVES}/d1": lambda _: httpx.Response(200, json=drive),
        f"{_FILES}/d1": {"id": "d1"},
        _FILES: {"files": []},
    }
    adapter, _ = _serve(monkeypatch, answers)
    page = await adapter.list_items(**_call({}, **chosen))
    assert (page.next_cursor or {})["drives"] == {"d1": ["1", "members"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(("account", "again"), [("77", False), ("78", True), (None, True)])
async def test_the_log_of_another_account_does_not_count(
    monkeypatch: pytest.MonkeyPatch, account: str | None, again: bool
) -> None:
    answers = {
        "/drive/v3/about": {"user": {"permissionId": account} if account else None},
        _CHANGES: {"changes": [], "newStartPageToken": "9"},
    }
    adapter, _ = _serve(monkeypatch, answers)
    cursor = {"changes": "7", "drives": {}, "scope": "2:*", "account": "77"}
    page = await adapter.delta_sync(**_call(cursor))
    assert page.full_pass_needed is again
    assert again or page.next_cursor == {**cursor, "changes": "9"}
