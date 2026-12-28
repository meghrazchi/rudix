"""The Wrike client and settings: errors, hosts, limits, and hostile answers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.wrike import client as client_module
from app.domains.connectors.providers.wrike import reader as reader_module
from app.domains.connectors.providers.wrike import walker as walker_module
from app.domains.connectors.providers.wrike.adapter import WrikeAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_wrike_support import Account

SPACE, LAUNCH, NOTES = "IEAAAAAAI4SPACE1", "IEAAAAAAI4LAUNCH", "IEAAAAAAI4NOTES1"
FILES = "files.s3.eu-west-1.amazonaws.com"


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, ConnectorPermissionError),
        (408, ConnectorProviderUnavailableError),
        (429, ConnectorRateLimitError),
        (500, ConnectorProviderUnavailableError),
        (400, ConnectorContentError),
    ],
)
async def test_errors(status: int, error: type[Exception]) -> None:
    account = Account()
    account.on("/account", status, json={})
    with pytest.raises(error):
        await account.full()


async def test_a_wait_time_is_obeyed() -> None:
    account = Account()
    account.on("/account", 429, headers={"Retry-After": "90"}, json={})
    with pytest.raises(ConnectorRateLimitError) as caught:
        await account.full()
    assert caught.value.retry_after_seconds == 90


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        ({"text": "<html>"}, ConnectorProviderUnavailableError),
        ({"text": "[" * 200_000}, ConnectorProviderUnavailableError),
        ({"json": []}, ConnectorContentError),
        ({"json": {"data": [1]}}, ConnectorContentError),
        ({"json": {"data": [], "nextPageToken": 5}}, ConnectorContentError),
        ({"json": {"data": [], "nextPageToken": "more"}}, ConnectorContentError),
        ({"json": {"data": []}}, ConnectorPermissionError),
        ({"json": {"data": [{}]}}, ConnectorContentError),
    ],
)
async def test_answers_without_the_expected_form(answer: dict, error: type[Exception]) -> None:
    account = Account()
    account.on("/account", **answer)
    with pytest.raises(error):
        await account.full()


async def test_a_network_error_is_temporary() -> None:
    account = Account()

    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    account.override = fail
    with pytest.raises(ConnectorProviderUnavailableError):
        await account.full()


@pytest.mark.parametrize(
    "credential",
    [
        {"access_token": ""},
        {"host": None},
        {"host": "evil.example.test"},
        {"host": "www.wrike.com.evil.example.test"},
        {"host": "WWW.WRIKE.COM"},
    ],
)
async def test_the_token_goes_to_no_other_host(credential: dict[str, Any]) -> None:
    account = Account()
    account.credential.update(credential)
    with pytest.raises(ConnectorAuthError):
        await account.full()
    assert not account.calls


@pytest.mark.parametrize("host", ["app-eu.wrike.com", "app-us2.wrike.com"])
async def test_the_other_data_centers(host: str) -> None:
    account = Account()
    account.credential["host"] = host
    account.service.api_hosts = frozenset({host})  # type: ignore[misc]
    items, _ = await account.full()
    assert {r.url.host for r in account.calls} == {host}
    assert items


def _redirect(location: str, file: httpx.Response) -> Any:
    def answer(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/download"):
            return httpx.Response(302, headers={"location": location})
        if request.url.host == FILES:
            assert "authorization" not in request.headers
            return file
        return None

    return answer


async def test_a_redirected_file_is_read_without_the_token() -> None:
    account = Account()
    account.override = _redirect(f"https://{FILES}/a?sig=1", httpx.Response(200, content=b"x"))
    assert (await account.download("attachment:A3"))[0] == b"x"


@pytest.mark.parametrize(
    "location",
    [
        "http://files.s3.amazonaws.com/a",
        "https://evil.example.test/a",
        "https://user@files.s3.amazonaws.com/a",
        "https://files.s3.amazonaws.com:8443/a",
        "https://wrike.com.evil.example.test/a",
        "",
    ],
)
async def test_a_hostile_file_address_is_refused(location: str) -> None:
    account = Account()
    account.override = _redirect(location, httpx.Response(200))
    with pytest.raises(ConnectorContentError):
        await account.download("attachment:A3")
    assert account.calls[-1].url.host == "www.wrike.com"


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (302, ConnectorContentError),
        (403, ConnectorContentError),
        (429, ConnectorRateLimitError),
        (503, ConnectorProviderUnavailableError),
    ],
)
async def test_trouble_at_the_file_storage(status: int, error: type[Exception]) -> None:
    account = Account()
    account.override = _redirect(f"https://{FILES}/a", httpx.Response(status))
    with pytest.raises(error):
        await account.download("attachment:A3")


async def test_an_oversized_file_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.connectors.providers.wrike import download

    monkeypatch.setattr(download, "MAX_FILE_BYTES", 4)
    account = Account()
    with pytest.raises(ConnectorContentError, match="larger"):
        await account.download("attachment:A3")


async def test_an_oversized_task_page_is_asked_again_in_smaller_pages() -> None:
    account = Account()
    sizes: list[str] = []

    def too_large(request: httpx.Request) -> httpx.Response | None:
        size = request.url.params.get("pageSize")
        if size is None:
            return None
        sizes.append(size)
        if int(size) > 1:
            return httpx.Response(200, content=b" " * (client_module.MAX_JSON_BYTES + 1))
        return None

    account.override = too_large
    items, _ = await account.full(page_size=4)
    assert sizes[:3] == ["4", "2", "1"] and "task:T5" in items


async def test_a_location_whose_tasks_cannot_be_listed() -> None:
    account = Account(locations=[LAUNCH, NOTES])
    account.on(f"{LAUNCH}/tasks", 403, json={})
    items, _ = await account.full()
    assert "task:T4" in items and "task:T1" not in items
    account.override = lambda r: (
        httpx.Response(403, json={}) if r.url.path.endswith("/tasks") else None
    )
    with pytest.raises(ConnectorPermissionError):
        await account.full()


async def test_one_task_page_too_large_even_alone() -> None:
    account = Account()
    big = b" " * (client_module.MAX_JSON_BYTES + 1)
    account.on(f"{SPACE}/tasks", content=big)
    with pytest.raises(ConnectorContentError, match="larger"):
        await account.full()


async def test_a_task_list_that_lost_its_place_starts_again() -> None:
    account = Account()
    failures = [1]

    def lose(request: httpx.Request) -> httpx.Response | None:
        if "nextPageToken" in request.url.params and failures:
            failures.pop()
            return httpx.Response(400, json={"error": "invalid_parameter"})
        return None

    account.override = lose
    items, _ = await account.full(page_size=2)
    assert "task:T5" in items
    account.override = lambda r: (
        httpx.Response(400, json={}) if "nextPageToken" in r.url.params else None
    )
    with pytest.raises(ConnectorContentError, match="lost the place"):
        await account.full(page_size=2)


async def test_a_page_that_repeats_ends_the_run() -> None:
    account = Account()
    account.on(f"{SPACE}/tasks", json={"data": [], "nextPageToken": "same"})
    with pytest.raises(ConnectorContentError, match="again and again"):
        await account.full()


@pytest.mark.parametrize("path", ["/tasks/T1/comments", "/tasks/T1/attachments"])
@pytest.mark.parametrize(("then", "removed"), [(404, True), (403, False), (200, False)])
async def test_a_task_that_cannot_be_completed_is_left_out(
    path: str, then: int, removed: bool
) -> None:
    account = Account()
    _, cursor = await account.full()
    account.service.edit()

    def refuse(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith(path):
            return httpx.Response(403, json={})
        if request.url.path.endswith("/tasks/T1") and then != 200:
            return httpx.Response(then, json={})
        return None

    account.override = refuse
    changes, _, _ = await account.delta(cursor)
    assert ("task:T1" in changes) is removed
    assert changes.get("task:T1") is None
    items, _ = await account.full()
    assert "task:T1" not in items and "task:T4" in items


async def test_project_files_that_cannot_be_listed_are_passed_over() -> None:
    account = Account()
    account.on(f"/folders/{LAUNCH}/attachments", 403, json={})
    items, _ = await account.full()
    assert f"project:{LAUNCH}" in items


async def test_one_refused_folder_or_parent_does_not_end_the_run() -> None:
    account = Account()
    account.service.tasks["T4"]["superTaskIds"] = ["P1"]

    def refuse(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if path.startswith("/api/v4/folders/") and path.endswith(NOTES):
            return httpx.Response(403, json={})
        if "/folders/" in path and "," in path:
            return httpx.Response(404, json={})
        if path.endswith("/tasks/P1"):
            return httpx.Response(403, json={})
        return None

    account.override = refuse
    items, _ = await account.full()
    assert "task:T4" in items and f"project:{LAUNCH}" in items


async def test_one_unreadable_folder_among_many_costs_few_requests() -> None:
    account = Account()
    service = account.service
    for number in range(100, 164):
        key = f"IEAAAAAAI4AAA{number}"
        service.folders[key] = {**service.folders[NOTES], "id": key}

    def refuse(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        single = path.startswith("/api/v4/folders/") and path.count("/") == 4
        return httpx.Response(403, json={}) if single and "AAA120" in path else None

    account.override = refuse
    await account.full()
    asked = [r for r in account.calls if r.url.path.count("/") == 4 and "/folders/" in r.url.path]
    assert len(asked) < 20


async def test_text_that_cannot_be_stored_is_repaired() -> None:
    account = Account()
    account.service.tasks["T4"].update(title="a\ud800b", description="c\ud800d")
    account.service.tasks["T4"]["createdDate"] = "0001-01-01T00:00:00+14:00"
    del account.service.tasks["T4"]["updatedDate"]
    body = json.dumps({"data": [account.service.tasks["T4"]]})
    account.on(f"{SPACE}/tasks", text=body)
    items, _ = await account.full()
    assert (
        items["task:T4"].title == "a\N{REPLACEMENT CHARACTER}b"
        and items["task:T4"].updated_at.year == 1970
    )


async def test_nothing_readable_ends_the_run() -> None:
    account = Account(locations=["IEAAAAAAI4GONE00"])
    with pytest.raises(ConnectorPermissionError):
        await account.full()


async def test_a_location_inside_another_is_listed_once() -> None:
    account = Account(locations=[SPACE, LAUNCH])
    await account.full()
    listed = {r.url.path for r in account.calls if r.url.path.endswith("/tasks")}
    assert listed == {f"/api/v4/folders/{SPACE}/tasks"}


async def test_a_location_that_vanishes_in_the_middle_of_a_run() -> None:
    account = Account(locations=[LAUNCH, NOTES])
    page = await account.adapter.list_items(**account._arguments({}, 1))
    cursor = {**page.next_cursor, "run": {**page.next_cursor["run"], "phase": "tasks", "index": 1}}
    account.adapter = account.new_adapter()
    account.on(f"{NOTES}/folders", 404, json={})
    page = await account.adapter.list_items(**account._arguments(cursor, 1))
    assert page.items == [] and "since" in page.next_cursor


async def test_too_many_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader_module, "MAX_FOLDERS", 1)
    with pytest.raises(ConnectorContentError, match="too many folders"):
        await Account().full()


async def test_many_new_tasks_ask_for_a_full_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    _, cursor = await account.full()
    account.service.edit()
    monkeypatch.setattr(walker_module, "MAX_NEW_TASKS", 0)
    assert (await account.delta(cursor))[2]


async def test_odd_entries_of_the_account_are_passed_over() -> None:
    account = Account()
    account.service.contacts["x"] = {"id": "..", "type": "Person"}
    account.service.contacts["y"] = {"id": "KUROBOT1", "type": "Robot", "deleted": False}
    account.service.contacts["z"] = {"id": "KUGONE01", "type": "Person", "deleted": True}
    account.service.folders["bad"] = {
        **account.service.folders[NOTES],
        "id": "..",
        "parentIds": [SPACE],
    }
    account.service.tasks["T4"]["permalink"] = "https://evil.example.test/x"
    account.service.tasks["T4"]["createdDate"] = "never"
    account.service.tasks["T4"]["updatedDate"] = "2026-01-01T00:00:00"
    account.service.tasks["T5"]["permalink"] = "https://www.wrike.com:abc/x"
    del account.service.tasks["T5"]["updatedDate"]
    del account.service.tasks["T5"]["createdDate"]
    account.on(
        f"{SPACE}/tasks",
        json={"data": [account.service.tasks["T4"], account.service.tasks["T5"]]},
    )
    items, _ = await account.full()
    assert items["task:T4"].source_url == "https://www.wrike.com/open.htm?id=T4"
    assert items["task:T4"].updated_at.tzinfo is not None
    assert items["task:T5"].updated_at.year == 1970


async def test_without_a_clock_of_its_own_the_adapter_uses_the_time_of_day() -> None:
    account = Account()
    account.adapter = WrikeAdapter(transport=httpx.MockTransport(account.handle))
    _, cursor = await account.full()
    assert datetime.fromisoformat(cursor["since"]) <= datetime.now(UTC)


async def test_long_texts_are_read_again_instead_of_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.connectors.providers.wrike import adapter

    monkeypatch.setattr(adapter, "MAX_REMEMBERED_CHARS", 1)
    account = Account()
    items, _ = await account.full()
    calls = len(account.calls)
    await account.download("task:T1", items["task:T1"].metadata)
    assert len(account.calls) > calls


@pytest.mark.parametrize(
    "config",
    [
        {"locations": []},
        {"locations": "IEAAAAAAI4SPACE1"},
        {"locations": ["a"] * 101},
        {"locations": [".."]},
        {"locations": ["a/b"]},
        {"include_attachments": "yes"},
        {"trust_inherited_sharing": None},
        {"open_public_spaces": 1},
    ],
)
async def test_bad_settings(config: dict) -> None:
    account = Account()
    account.credential.update(config)
    with pytest.raises(ConnectorContentError):
        await account.full()
    assert not account.calls


async def test_a_job_for_one_source_reads_only_that() -> None:
    account = Account()
    arguments = {**account._arguments({}, 20), "provider_source_id": NOTES}
    page = await account.adapter.list_items(**arguments)
    assert [item.provider_item_id for item in page.items] == ["task:T4"]


async def test_sources_to_choose_from() -> None:
    account = Account()

    async def sources(**kwargs: Any) -> Any:
        return await account.adapter.discover_sources(
            decrypted_credential=account.credential, **kwargs
        )

    first = await sources(page_size=2)
    assert [s.source_type for s in first.sources] == ["space", "space"]
    rest = await sources(cursor=first.next_cursor, page_size=50)
    assert rest.next_cursor is None
    assert {s.source_type for s in rest.sources} == {"folder", "project"}
    launch = next(s for s in rest.sources if s.provider_source_id == LAUNCH)
    assert launch.parent_provider_source_id == SPACE
    assert [s.name for s in (await sources(query=" LAUN ")).sources] == ["Launch"]
    account.on("/folders", json={"data": [{"id": "A", "scope": "WsFolder"}]})
    assert (await sources()).sources[0].name == "Untitled"
    for cursor in ("x", "-1", "1" * 12):
        with pytest.raises(ConnectorContentError):
            await sources(cursor=cursor)
