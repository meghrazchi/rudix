"""Box connector: full pass, access, downloads, groups, discovery, errors."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.domains.admin.services.audit_service import sanitize_metadata
from app.domains.connectors.providers.box import collaborations, config, walk
from app.domains.connectors.providers.box.access import (
    collaboration_reader,
    item_access,
    parse_time,
    user_principal,
)
from app.domains.connectors.providers.box.adapter import BoxConnectorAdapter
from app.domains.connectors.providers.box.client import BoxClient
from app.domains.connectors.providers.box.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.box.registration import REGISTRATION
from app.domains.connectors.providers.box.session import ancestors
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup_schema import (
    SettingsError,
    checked_changes,
    current_settings,
    missing_settings,
)
from tests.connector_contract import setup_problems, shared_state
from tests.test_connector_box_support import (
    CONN,
    ORG,
    TOKEN,
    FakeBox,
    call_args,
    collab,
    credential,
    full_pass,
    standard_box,
    user,
)


def readers(item: Any) -> set[str]:
    assert item.access.mode is ItemAccessMode.restricted
    return {f"{r.kind.value}:{r.provider_id}" for r in item.access.readers}


def test_registration_is_discovered_and_read_only_by_default() -> None:
    assert PROVIDER_KEY == REGISTRATION.key == "box"
    assert isinstance(ADAPTER, BoxConnectorAdapter)
    registered = default_provider_registry.require("box")
    assert registered.reports_access and registered.source_field == "folder_ids"
    assert default_provider_registry.validate_scopes("box", None) == ["root_readonly"]


def test_config_values_survive_credential_sanitizing() -> None:
    values = {"folder_ids": ["123456789012"], "file_types": ["pdf"], "max_file_size_mb": 5}
    assert sanitize_metadata(values) == values


async def test_contract_suite() -> None:
    box = standard_box()
    await run_adapter_contract_suite(
        box.adapter(), organization_id=ORG, connection_id=CONN, credential=credential()
    )


async def test_full_pass_walks_only_chosen_folders_in_pages() -> None:
    box = standard_box()
    box.page = 1
    items, cursor = await full_pass(box.adapter())
    assert set(items) == {"folder:10", "folder:11", "file:1", "file:3"}
    assert cursor["phase"] == "full"
    file = items["file:3"]
    assert file.provider_parent_id == "folder:11"
    assert file.root_provider_item_id == "folder:10"
    assert file.source_url == "https://app.box.com/file/3"
    assert file.mime_type == "text/plain"
    assert not box.paths("/2.0/folders/20")


async def test_cursor_survives_a_restart_and_stays_json() -> None:
    box = standard_box()
    box.page = 1
    seen: set[str] = set()
    cursor: dict[str, Any] = {}
    while True:
        # A new adapter for every page: nothing but the cursor carries over.
        page = await box.adapter().list_items(**call_args(cursor))
        seen.update(item.provider_item_id for item in page.items)
        if not page.has_more:
            break
        cursor = json.loads(json.dumps(page.next_cursor))
    assert seen == {"folder:10", "folder:11", "file:1", "file:3"}


async def test_repeat_gives_same_hashes_and_edit_and_delete_show() -> None:
    box = standard_box()
    first, _ = await full_pass(box.adapter())
    box.files["1"]["name"] = "renamed.txt"
    again, _ = await full_pass(box.adapter())
    assert {k: v.content_hash for k, v in first.items()} == {
        k: v.content_hash for k, v in again.items()
    }
    box.files["1"]["sha1"] = "new"
    del box.files["3"]
    changed, _ = await full_pass(box.adapter())
    assert changed["file:1"].content_hash != first["file:1"].content_hash
    assert "file:3" not in changed


async def test_change_detection_without_sha1() -> None:
    box = standard_box()
    box.files["1"].update(sha1=None, file_version={"id": "7"})
    box.files["3"].update(sha1=None)
    first, _ = await full_pass(box.adapter())
    box.files["1"]["file_version"] = {"id": "8"}
    box.files["3"]["size"] = 11
    second, _ = await full_pass(box.adapter())
    for key in ("file:1", "file:3"):
        assert first[key].content_hash != second[key].content_hash


async def test_size_and_type_filters_and_source_override() -> None:
    box = standard_box()
    box.files["1"]["size"] = 2 * 1024 * 1024
    box.files["3"]["name"] = "data.json"
    items, _ = await full_pass(
        box.adapter(),
        decrypted_credential=credential(file_types="pdf, .JSON", max_file_size_mb=1),
    )
    assert set(items) == {"folder:10", "folder:11", "file:3"}
    box.files["3"]["name"] = "doc3.txt"
    scoped, _ = await full_pass(box.adapter(), provider_source_id="11", external_source_id=CONN)
    assert set(scoped) == {"folder:11", "file:3"}
    assert str(scoped["file:3"].external_source_id) == CONN


async def test_nested_chosen_folder_is_walked_once() -> None:
    box = standard_box()
    box.page = 100
    cursor: dict[str, Any] = {}
    seen: list[str] = []
    args = {"decrypted_credential": credential(folder_ids=["10", "11"])}
    while True:
        page = await box.adapter().list_items(**call_args(cursor, **args))
        seen.extend(item.provider_item_id for item in page.items)
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert sorted(seen) == ["file:1", "file:3", "folder:10", "folder:11"]


async def test_access_cascades_and_ignores_shared_links() -> None:
    box = standard_box()
    box.add_folder("5")
    box.folders["10"]["parent_id"] = "5"
    box.collabs["folder:5"] = [collab(user("500"))]
    box.files["3"].update(has_collaborations=True, shared_link={"access": "open"})
    box.collabs["file:3"] = [
        collab(user("400"), "previewer"),
        collab(user("401"), "uploader"),
        collab(user("402"), status="pending"),
        collab(user("403"), expires_at="2001-01-01T00:00:00Z"),
    ]
    items, _ = await full_pass(box.adapter())
    assert readers(items["file:1"]) == {"user:100", "user:200", "user:500"}
    assert readers(items["file:3"]) == {"user:100", "user:200", "user:500", "user:400", "group:900"}
    # Folder collaborations are read once per run; files without any are not asked.
    paths = box.paths("/2.0/folders/10/collaborations")
    assert len(paths) == 1
    assert not box.paths("/2.0/files/1/collaborations")


async def test_removed_member_changes_the_digest_only() -> None:
    box = standard_box()
    first, _ = await full_pass(box.adapter())
    box.collabs["folder:10"] = []
    second, _ = await full_pass(box.adapter())
    assert readers(second["file:1"]) == {"user:100"}
    assert first["file:1"].acl_hash != second["file:1"].acl_hash
    assert first["file:1"].content_hash == second["file:1"].content_hash


@pytest.mark.parametrize("status", [403, 404, 400])
async def test_unreadable_collaborations_are_unknown(status: int) -> None:
    box = standard_box()
    box.fail["/folders/11/collaborations"] = httpx.Response(status)
    items, _ = await full_pass(box.adapter())
    assert items["file:3"].access.mode is ItemAccessMode.unknown
    assert items["folder:11"].access.mode is ItemAccessMode.unknown
    assert items["file:1"].access.mode is ItemAccessMode.restricted


async def test_endless_collaboration_pages_are_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    box = standard_box()
    box.page = 1
    box.collabs["folder:10"] = [collab(user("200")), collab(user("201"))]
    items, _ = await full_pass(box.adapter())
    assert readers(items["file:1"]) == {"user:100", "user:200", "user:201"}
    monkeypatch.setattr(collaborations, "_MAX_PAGES", 1)
    items, _ = await full_pass(box.adapter())
    assert items["file:1"].access.mode is ItemAccessMode.unknown


def test_access_edge_cases() -> None:
    now = parse_time("2026-01-01T00:00:00")
    assert now is not None and now.tzinfo is not None
    assert parse_time("nonsense") is None and parse_time(None) is None
    assert user_principal(None) is None
    assert user_principal({"id": "2"}) is None
    assert user_principal({"id": ""}) is None
    assert user_principal({"id": "3", "is_active": False}) is None
    anonymous = user_principal({"id": "3", "login": "no-address"})
    assert anonymous is not None and anonymous.email is None
    for entry in (
        collab(user("1"), "mystery"),
        collab(user("1"), expires_at="bad"),
        {"status": "accepted", "role": "viewer"},
        collab({"type": "group", "id": ""}),
        collab({"type": "app", "id": "1"}),
    ):
        assert collaboration_reader(entry, now=now) is None
    assert collaboration_reader(collab(user("1"), expires_at="2027-01-01T00:00:00Z"), now=now)
    assert item_access([[]], owner=None).readers == ()


async def test_another_connection_never_sees_remembered_readers() -> None:
    """Two organizations with the same token and the same folder ids."""
    box = standard_box()
    box.page = 1
    adapter = box.adapter()
    ours = credential(connection_scope="org-a:1")
    theirs = credential(connection_scope="org-b:2")
    first = await adapter.list_items(**call_args({}, decrypted_credential=ours))
    assert first.next_cursor is not None
    cursor = first.next_cursor
    before = await adapter.list_items(**call_args(cursor, decrypted_credential=ours))
    box.collabs["folder:10"] = [collab(user("999"))]
    # The same run of the same connection remembers the folder ...
    again = await adapter.list_items(**call_args(cursor, decrypted_credential=ours))
    assert readers(again.items[0]) == readers(before.items[0])
    # ... another connection reads it itself, even with an identical cursor.
    other = await adapter.list_items(**call_args(cursor, decrypted_credential=theirs))
    assert readers(other.items[0]) == {"user:100", "user:999"}
    with pytest.raises(ValueError, match="which connection"):
        await adapter.list_items(
            **call_args(cursor, decrypted_credential=credential(connection_scope=""))
        )


def test_setup_asks_only_for_folders() -> None:
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(BoxConnectorAdapter()) == []
    assert missing_settings(REGISTRATION, {}) == ["folder_ids"]
    values = current_settings(REGISTRATION, {"folder_ids": ["10"]})
    assert checked_changes(REGISTRATION, values) == values
    with pytest.raises(SettingsError):
        checked_changes(REGISTRATION, {"folder_ids": ["0"]})


@pytest.mark.parametrize(
    "extra",
    [
        {"folder_ids": []},
        {"folder_ids": None},
        {"folder_ids": "0"},
        {"folder_ids": ["../x"]},
        {"folder_ids": {"a": 1}},
        {"folder_ids": [str(i) for i in range(1, 200)]},
        {"file_types": ["exe"]},
        {"max_file_size_mb": "big"},
        {"max_file_size_mb": -1},
    ],
)
async def test_bad_settings_fail_before_any_request(extra: dict[str, Any]) -> None:
    box = standard_box()
    with pytest.raises(ConnectorContentError):
        await box.adapter().list_items(
            **call_args({}, decrypted_credential={**credential(), **extra})
        )
    assert not box.requests


def test_size_limit_never_exceeds_the_installation_limit() -> None:
    assert config.limits({})[1] <= config.DEFAULT_MAX_MB * 1024 * 1024
    _, size = config.limits({"max_file_size_mb": 100000})
    assert size <= config.settings.max_upload_size_mb * 1024 * 1024


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(429, headers={"retry-after": "7"}), ConnectorRateLimitError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (httpx.Response(302), ConnectorProviderUnavailableError),
        (httpx.Response(409), ConnectorContentError),
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[1]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={}), ConnectorProviderUnavailableError),
    ],
)
async def test_listing_errors_fail_the_pass(
    response: httpx.Response, error: type[Exception]
) -> None:
    box = standard_box()
    box.fail["/folders/10/items"] = response
    with pytest.raises(error) as caught:
        await full_pass(box.adapter())
    assert TOKEN not in str(caught.value)
    if isinstance(caught.value, ConnectorRateLimitError):
        assert caught.value.retry_after_seconds == 7


async def test_connection_errors_and_missing_token() -> None:
    def explode(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow")

    adapter = BoxConnectorAdapter(transport=httpx.MockTransport(explode))
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(adapter)
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter.download_file_content(
            provider_item_id="file:1", mime_type=None, decrypted_credential=credential()
        )
    with pytest.raises(ConnectorAuthError):
        BoxClient("")


async def test_repeated_marker_is_an_error() -> None:
    box = standard_box()
    box.fail["/folders/10/items"] = httpx.Response(200, json={"entries": [], "next_marker": "m"})
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(box.adapter())


async def test_missing_or_trashed_chosen_folder_never_ends_quietly() -> None:
    box = standard_box()
    box.folders["10"]["item_status"] = "trashed"
    with pytest.raises(ConnectorPermissionError):
        await full_pass(box.adapter())
    del box.folders["10"]
    with pytest.raises(ConnectorPermissionError):
        await full_pass(box.adapter())
    box = standard_box()
    box.fail["/folders/10/items"] = httpx.Response(404)
    with pytest.raises(ConnectorPermissionError):
        await full_pass(box.adapter())


async def test_subfolder_deleted_while_walking_is_skipped() -> None:
    box = standard_box()
    box.fail["/folders/11/items"] = httpx.Response(404)
    items, _ = await full_pass(box.adapter())
    assert set(items) == {"folder:10", "folder:11", "file:1"}


async def test_depth_limit_and_stale_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    box = standard_box()
    monkeypatch.setattr(walk, "MAX_DEPTH", 1)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(box.adapter())
    with pytest.raises(ConnectorProviderUnavailableError):
        await box.adapter().list_items(**call_args({"phase": "full", "cfg": "other"}))
    monkeypatch.setattr(walk, "MAX_DEPTH", 50)
    monkeypatch.setattr(walk, "MAX_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
        await full_pass(box.adapter())


def test_bad_folder_paths_are_errors() -> None:
    with pytest.raises(ConnectorProviderUnavailableError):
        ancestors({})
    with pytest.raises(ConnectorProviderUnavailableError):
        ancestors({"path_collection": {"entries": ["x"]}})


async def _download(box: FakeBox, item: str = "file:1", **extra: Any) -> Any:
    return await box.adapter().download_file_content(
        provider_item_id=item, mime_type=None, decrypted_credential=credential(**extra)
    )


async def test_download_follows_box_host_without_the_token() -> None:
    box = standard_box()
    assert await _download(box) == (b"file-bytes", "doc1.txt", "text/plain")
    hosts = {r.url.host: r.headers.get("authorization") for r in box.requests}
    assert hosts["api.box.com"] == f"Bearer {TOKEN}"
    assert hosts["dl.boxcloud.com"] is None
    assert await _download(box, "file:2") is None
    assert await _download(box, "folder:10") is None
    assert await _download(box, "file:../1") is None


@pytest.mark.parametrize(
    "location",
    [
        "http://dl.boxcloud.com/x",
        "https://evil.example/x",
        "https://boxcloud.com.evil.example/x",
        "https://evilboxcloud.com/x",
        "https://dl.boxcloud.com:8443/x",
        "https://dl.boxcloud.com:99999/x",
        "https://a@dl.boxcloud.com/x",
        "https://evil.example\\@dl.boxcloud.com/x",
        "/relative",
        "",
    ],
)
async def test_download_refuses_other_hosts(location: str) -> None:
    box = standard_box()
    box.redirect = location
    with pytest.raises(ConnectorContentError):
        await _download(box)
    assert {r.url.host for r in box.requests} == {"api.box.com"}


async def test_download_limits() -> None:
    box = standard_box()
    box.files["1"]["size"] = 5 * 1024 * 1024
    with pytest.raises(ConnectorContentError):
        await _download(box, max_file_size_mb=1)
    box.files["1"]["size"] = None
    with pytest.raises(ConnectorContentError):
        await _download(box)
    client = BoxClient(TOKEN, transport=httpx.MockTransport(box.handle))
    async with client:
        with pytest.raises(ConnectorContentError):
            await client.download("1", max_bytes=3)
        box.redirect = "https://api.box.com/2.0/files/1/content"
        with pytest.raises(ConnectorContentError):
            await client.download("1", max_bytes=100)


async def test_download_errors_and_endless_redirects() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.box.com":
            return httpx.Response(302, headers={"location": "https://dl.boxcloud.com/a"})
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "https://dl.boxcloud.com/a"})
        return httpx.Response(200)

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    async with BoxClient(TOKEN, transport=httpx.MockTransport(answer)) as client:
        with pytest.raises(ConnectorContentError, match="too often"):
            await client.download("1", max_bytes=10)
    async with BoxClient(TOKEN, transport=httpx.MockTransport(broken)) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.download("1", max_bytes=10)


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(202, headers={"retry-after": "2"}), ConnectorProviderUnavailableError),
        (httpx.Response(429, headers={"retry-after": "9"}), ConnectorRateLimitError),
        (httpx.Response(401), ConnectorAuthError),
    ],
)
async def test_download_failures_reach_the_engine(
    response: httpx.Response, error: type[Exception]
) -> None:
    transport = httpx.MockTransport(lambda request: response)
    async with BoxClient(TOKEN, transport=transport) as client:
        with pytest.raises(error):
            await client.download("1", max_bytes=10)


async def test_group_members() -> None:
    box = standard_box()
    box.groups["901"] = [user("1"), user("2"), user("3")]
    adapter = box.adapter()
    groups = await adapter.fetch_group_members(
        group_ids=["901", "404404", "bad"], decrypted_credential=credential()
    )
    by_id = {g.group_id: [m.provider_id for m in g.members] for g in groups}
    # A deleted group has nobody; a malformed id is left out; user 2 is the anonymous user.
    assert by_id == {"901": ["1", "3"], "404404": []}


async def test_group_paging_and_unreadable_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    box = standard_box()
    box.groups["901"] = [user("1"), user("3"), user("4")]
    monkeypatch.setattr(collaborations, "_PAGE", 1)
    adapter = box.adapter()
    ask = {"group_ids": ["901"], "decrypted_credential": credential()}
    assert len((await adapter.fetch_group_members(**ask))[0].members) == 3
    monkeypatch.setattr(collaborations, "_MAX_OFFSET", 1)
    assert await adapter.fetch_group_members(**ask) == []
    box.fail["/groups/901/memberships"] = httpx.Response(403)
    assert await adapter.fetch_group_members(**ask) == []
    box.fail["/groups/901/memberships"] = httpx.Response(200, json={})
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter.fetch_group_members(**ask)


async def test_discover_folders() -> None:
    box = standard_box()
    box.add_file("9", "0")
    adapter = box.adapter()
    cred = credential()
    page = await adapter.discover_sources(decrypted_credential=cred, page_size=2)
    assert [s.provider_source_id for s in page.sources] == ["10", "20"]
    rest = await adapter.discover_sources(
        decrypted_credential=cred, cursor=page.next_cursor, page_size=2
    )
    assert (rest.sources, rest.next_cursor) == ([], None)
    first = await adapter.discover_sources(decrypted_credential=cred, query="Folder", page_size=2)
    second = await adapter.discover_sources(
        decrypted_credential=cred, query="Folder", page_size=2, cursor=first.next_cursor
    )
    assert [s.name for s in [*first.sources, *second.sources]] == [
        "Folder 10",
        "Folder 11",
        "Folder 20",
    ]
    assert second.next_cursor is None
