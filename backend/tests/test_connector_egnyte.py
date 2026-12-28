"""Egnyte: the walk, the events, downloads, and what each of them costs."""

from __future__ import annotations

import hashlib
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.egnyte.adapter import EgnyteConnectorAdapter
from app.domains.connectors.providers.egnyte.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
    Download,
)
from tests.test_connector_egnyte_access import CREDENTIAL, PEOPLE

IDS = {"organization_id": str(uuid4()), "connection_id": str(uuid4())}
WALKER = "app.domains.connectors.providers.egnyte.walker"


class Egnyte:
    """Folders by path. Each has an id, files, and its effective permissions."""

    def __init__(self) -> None:
        self.folders: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.replace: dict[str, list[httpx.Response]] = {}
        self.content: dict[str, bytes] = {}
        self.cap = 200
        self.oldest = 0
        self.no_perms: set[str] = set()
        for path in ("/Shared", "/Shared/Docs", "/Shared/Docs/Sub", "/Shared/Other"):
            self.folder(path)
        self.file("/Shared/Docs", "a.txt")
        self.file("/Shared/Docs/Sub", "b.txt")
        self.credential = {**CREDENTIAL, "folders": ["Docs"]}
        self.adapter = EgnyteConnectorAdapter(httpx.MockTransport(self.answer), lambda: 0.0)

    def folder(self, path: str, reader: str = "Vera") -> None:
        name = path.rpartition("/")[2]
        grants = [{"subject": "olga", "permission": "Owner"}]
        grants.append({"subject": reader, "permission": "Viewer"})
        self.folders[path] = {"id": name, "files": {}, "permissions": {"users": grants}}

    def file(self, folder: str, name: str, text: str = "text", **more: Any) -> str:
        file_id = f"id-{name.replace('.', '-')}"
        self.content[file_id] = text.encode()
        self.folders[folder]["files"][file_id] = {
            "name": name,
            "size": len(text),
            "group_id": file_id,
            "entry_id": f"v-{text}",
            "checksum": hashlib.sha512(text.encode()).hexdigest(),
            "is_folder": False,
            "path": f"{folder}/{name}",
            "parent_id": self.folders[folder]["id"],
            "last_modified": "Tue, 02 Apr 2019 05:12:44 GMT",
            **more,
        }
        return file_id

    def event(self, action: str, target: str = "", source: str = "", **data: Any) -> None:
        kind = "permission_change" if action == "perms" else "file_system"
        paths = {"target_path": target, "source_path": source}
        self.events.append(
            {
                "id": len(self.events) + 1,
                "type": kind,
                "action": action,
                "data": {**{k: v for k, v in paths.items() if v}, **data},
            }
        )

    def answer(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "acme.egnyte.com" and request.method == "GET"
        path, query = request.url.path, dict(request.url.params)
        self.calls.append(path)
        if self.replace.get(path):
            return self.replace[path].pop(0)
        if path == "/pubapi/v1/events/cursor":
            return httpx.Response(200, json={"latest_event_id": len(self.events)})
        if path == "/pubapi/v2/events":
            return self._events(int(query["id"]))
        if path.startswith("/pubapi/v2/"):
            rows = PEOPLE if path.endswith("users") else []
            return httpx.Response(200, json={"totalResults": len(rows), "resources": rows})
        name = path.rpartition("/")[2]
        if path.startswith("/pubapi/v1/fs-content/ids/file/"):
            found = self.content.get(name)
            return httpx.Response(200, content=found) if found else httpx.Response(404)
        if path.startswith("/pubapi/v1/fs/ids/file/"):
            files = {k: v for folder in self.folders.values() for k, v in folder["files"].items()}
            return httpx.Response(200, json=files[name]) if name in files else httpx.Response(404)
        if path.startswith("/pubapi/v1/fs/ids/folder/"):
            by_id = [p for p, folder in self.folders.items() if folder["id"] == name]
            return self._folder(by_id[0] if by_id else "", query)
        wanted = path.removeprefix("/pubapi/v1/fs").casefold()
        return self._folder(next((p for p in self.folders if p.casefold() == wanted), ""), query)

    def _events(self, start: int) -> httpx.Response:
        if start < self.oldest:
            return httpx.Response(404)
        shown = self.events[start : start + 100]
        if not shown:
            return httpx.Response(204)
        return httpx.Response(200, json={"latest_id": start + len(shown), "events": shown})

    def _folder(self, path: str, query: dict[str, str]) -> httpx.Response:
        if path not in self.folders:
            return httpx.Response(404)
        if query.get("perms") and path in self.no_perms:
            return httpx.Response(403)
        folder = self.folders[path]
        body = {"name": path.rpartition("/")[2], "path": path, "folder_id": folder["id"]}
        body |= {"is_folder": True, "parent_id": "above", "lastModified": 1554181964000}
        if query.get("perms"):
            body["permissions"] = folder["permissions"]
        below = [
            {"name": p.rpartition("/")[2], "folder_id": f["id"], "is_folder": True, "path": p}
            for p, f in self.folders.items()
            if p.rpartition("/")[0] == path
        ]
        rows = [*below, *folder["files"].values()]
        start = int(query.get("offset", "0"))
        shown = rows[start : start + min(int(query.get("count", "9")), self.cap)]
        body |= {"total_count": len(rows), "folders": [r for r in shown if r["is_folder"]]}
        return httpx.Response(200, json=body | {"files": [r for r in shown if not r["is_folder"]]})

    # -- runs ----------------------------------------------------------------------------

    async def page(self, name: str, cursor: dict[str, Any]) -> Any:
        return await getattr(self.adapter, name)(
            **IDS,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=self.credential,
            cursor=cursor,
            page_size=100,
        )

    async def full(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """All items by id, and the cursor of the last request."""
        items: dict[str, Any] = {}
        cursor: dict[str, Any] = {}
        for _ in range(60):
            page = await self.page("list_items", cursor)
            items.update((item.provider_item_id, item) for item in page.items)
            if not page.has_more:
                assert page.next_cursor is None
                self.calls.clear()
                return items, cursor
            assert page.next_cursor != cursor
            cursor = page.next_cursor
        raise AssertionError("the walk does not end")

    async def delta(self, cursor: dict[str, Any]) -> tuple[dict[str, DeltaItem], DeltaPage]:
        changes: dict[str, DeltaItem] = {}
        for _ in range(60):
            page = await self.page("delta_sync", cursor)
            changes.update((change.provider_item_id, change) for change in page.items)
            if not page.has_more:
                return changes, page
            cursor = page.next_cursor
        raise AssertionError("the changes do not end")


@pytest.fixture
def egnyte() -> Egnyte:
    return Egnyte()


def readers(item: Any) -> set[str]:
    return {reader.provider_id for reader in item.access.readers}


def names(changes: dict[str, DeltaItem]) -> dict[str, bool]:
    return {key: change.is_deleted for key, change in changes.items()}


ALL = {"folder:Docs", "folder:Sub", "file:id-a-txt", "file:id-b-txt"}


async def test_contract(egnyte: Egnyte) -> None:
    await run_adapter_contract_suite(egnyte.adapter, credential=egnyte.credential, **IDS)


async def test_full_pass(egnyte: Egnyte) -> None:
    items, _ = await egnyte.full()
    assert set(items) == ALL
    root, file = items["folder:Docs"], items["file:id-b-txt"]
    assert root.provider_parent_id is None
    assert items["folder:Sub"].provider_parent_id == "folder:above"
    assert file.provider_parent_id == "folder:Sub"
    assert file.source_url == "https://acme.egnyte.com/navigate/file/id-b-txt"
    assert file.updated_at.isoformat() == root.updated_at.isoformat() == "2019-04-02T05:12:44+00:00"
    assert readers(file) == {"1", "2"}
    # The same again gives the same hashes; only the bytes of a file count.
    egnyte.folders["/Shared/Docs/Sub"]["files"]["id-b-txt"]["name"] = "c.txt"
    again, _ = await egnyte.full()
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in items.items()
    }
    egnyte.file("/Shared/Docs/Sub", "b.txt", "other")
    again, _ = await egnyte.full()
    assert again["file:id-b-txt"].content_hash != file.content_hash


async def test_the_first_pass_costs_one_request_per_folder(egnyte: Egnyte) -> None:
    await egnyte.page("list_items", {})
    assert egnyte.calls == [
        "/pubapi/v1/events/cursor",
        "/pubapi/v1/fs/ids/folder/Docs",
        "/pubapi/v2/users",
        "/pubapi/v2/groups",
    ]


async def test_quiet_run_costs_one_request(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    changes, page = await egnyte.delta(cursor)
    assert (changes, page.full_pass_needed, egnyte.calls) == ({}, False, ["/pubapi/v2/events"])


async def test_unwanted_files_are_left_out(egnyte: Egnyte) -> None:
    for name, size in (("p.png", 4), ("huge.txt", 10**9), ("empty.txt", 0)):
        egnyte.file("/Shared/Docs", name, size=size)
    items, _ = await egnyte.full()
    assert set(items) == ALL


@pytest.mark.parametrize("modified", [None, "nonsense", 5])
async def test_times_that_are_missing(egnyte: Egnyte, modified: object) -> None:
    egnyte.file("/Shared/Docs", "a.txt", last_modified=modified, checksum=None, entry_id=None)
    items, _ = await egnyte.full()
    assert items["file:id-a-txt"].updated_at.year == 1970
    egnyte.file("/Shared/Docs", "a.txt", last_modified="Tue, 02 Apr 2019 05:12:44")
    items, _ = await egnyte.full()
    assert items["file:id-a-txt"].updated_at.tzinfo is not None


async def test_large_folders_are_read_to_the_end(egnyte: Egnyte) -> None:
    for number in range(7):
        egnyte.file("/Shared/Docs", f"n{number}.txt")
    for cap in (1, 2, 3):
        egnyte.cap = cap
        items, _ = await egnyte.full()
        assert len(items) == len(ALL) + 7


async def test_a_folder_that_changes_while_it_is_read_starts_again(egnyte: Egnyte) -> None:
    egnyte.cap = 3
    for number in range(5):
        egnyte.file("/Shared/Docs", f"n{number}.txt")
    page = await egnyte.page("list_items", {})
    # One file goes and another comes: the number stays, but everything moved up by one.
    files = egnyte.folders["/Shared/Docs"]["files"]
    del files["id-a-txt"], files["id-n0-txt"]
    egnyte.file("/Shared/Docs", "z.txt")
    egnyte.file("/Shared/Docs", "zz.txt")
    seen: set[str] = set()
    while page.has_more:
        seen |= {item.provider_item_id for item in page.items}
        page = await egnyte.page("list_items", page.next_cursor)
    assert {f"file:id-n{number}-txt" for number in range(1, 5)} <= seen
    assert {"file:id-z-txt", "file:id-zz-txt"} <= seen


async def test_a_file_deleted_between_two_pages_hides_no_other(egnyte: Egnyte) -> None:
    egnyte.cap = 3
    for number in range(5):
        egnyte.file("/Shared/Docs", f"n{number}.txt")
    page = await egnyte.page("list_items", {})
    del egnyte.folders["/Shared/Docs"]["files"]["id-a-txt"]
    page = await egnyte.page("list_items", page.next_cursor)
    assert page.items == [] and page.next_cursor["pending"][-1]["offset"] == 0
    seen: set[str] = set()
    while page.has_more:
        seen |= {item.provider_item_id for item in page.items}
        page = await egnyte.page("list_items", page.next_cursor)
    assert {f"file:id-n{number}-txt" for number in range(5)} <= seen


async def test_a_folder_that_never_ends_is_an_error(egnyte: Egnyte) -> None:
    empty = {"name": "Docs", "path": "/Shared/Docs", "folder_id": "Docs", "is_folder": True}
    answer = [httpx.Response(200, json={**empty, "total_count": 5}) for _ in range(9)]
    egnyte.replace["/pubapi/v1/fs/ids/folder/Docs"] = answer
    with pytest.raises(ConnectorProviderUnavailableError, match="keeps changing"):
        await egnyte.full()


@pytest.mark.parametrize(
    "change",
    [
        *({"total_count": None}, {"total_count": -1}, {"path": None}, {"folder_id": "a/b"}),
        *({"files": "x"}, {"folders": [5]}, {"files": [{"name": "x.txt"}], "total_count": 1}),
    ],
)
async def test_an_incomplete_page_never_ends_the_pass(
    egnyte: Egnyte, change: dict[str, Any]
) -> None:
    body = {"name": "Docs", "path": "/Shared/Docs", "folder_id": "Docs", "is_folder": True}
    answer = httpx.Response(200, json={**body, "total_count": 0, **change})
    egnyte.replace["/pubapi/v1/fs/ids/folder/Docs"] = [answer]
    with pytest.raises(ConnectorProviderUnavailableError):
        await egnyte.full()


async def test_folders_whose_permissions_cannot_be_read_are_closed(egnyte: Egnyte) -> None:
    egnyte.no_perms.add("/Shared/Docs/Sub")
    items, _ = await egnyte.full()
    assert items["file:id-b-txt"].access == ItemAccess.unknown()
    assert readers(items["file:id-a-txt"]) == {"1", "2"}


async def test_a_lost_permission_ends_the_run(egnyte: Egnyte) -> None:
    path = "/pubapi/v1/fs/ids/folder/Sub"
    egnyte.replace[path] = [httpx.Response(403), httpx.Response(403)]
    with pytest.raises(ConnectorPermissionError, match="administrator"):
        await egnyte.full()


async def test_private_folders_are_never_read(egnyte: Egnyte) -> None:
    egnyte.folders["/Private/Docs"] = egnyte.folders.pop("/Shared/Docs")
    items, _ = await egnyte.full()
    assert items == {}


async def test_folders_that_are_gone(egnyte: Egnyte) -> None:
    egnyte.credential = {**egnyte.credential, "folders": ["Docs", "Gone"]}
    items, _ = await egnyte.full()
    assert set(items) == ALL
    # When none is left, nothing is removed and the admin hears about it.
    egnyte.credential = {**egnyte.credential, "folders": ["Gone"]}
    with pytest.raises(ConnectorPermissionError, match="choose the folders again"):
        await egnyte.full()


async def test_somebody_new_is_looked_up(egnyte: Egnyte) -> None:
    egnyte.folder("/Shared/Docs/Sub", reader="stranger")
    items, _ = await egnyte.full()
    assert readers(items["folder:Sub"]) == {"1"}


async def test_too_many_folders(egnyte: Egnyte, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f"{WALKER}._MAX_PENDING", 0)
    with pytest.raises(ConnectorPermissionError, match="smaller"):
        await egnyte.full()


async def test_settings_and_sign_in_are_needed(egnyte: Egnyte) -> None:
    good = egnyte.credential
    egnyte.credential = {**good, "folders": []}
    with pytest.raises(ConnectorPermissionError, match="at least one"):
        await egnyte.page("delta_sync", {})
    egnyte.credential = {**good, "access_token": ""}
    with pytest.raises(ConnectorAuthError):
        await egnyte.full()


async def test_other_settings_start_again(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    egnyte.credential = {**egnyte.credential, "folders": ["Other"]}
    changes, page = await egnyte.delta(cursor)
    assert (changes, page.full_pass_needed, egnyte.calls) == ({}, True, [])
    again = await egnyte.page("list_items", cursor)
    assert [item.provider_item_id for item in again.items] == ["folder:Other"]


# -- downloads -----------------------------------------------------------------------------------


async def read(egnyte: Egnyte, item: Any) -> Any:
    egnyte.calls.clear()
    return await egnyte.adapter.download_file_content(
        provider_item_id=item.provider_item_id,
        mime_type=item.mime_type,
        decrypted_credential=egnyte.credential,
        metadata=item.metadata,
    )


async def test_the_text_that_was_listed_costs_one_request(egnyte: Egnyte) -> None:
    items, _ = await egnyte.full()
    found = await read(egnyte, items["file:id-a-txt"])
    assert tuple(found) == (b"text", "a.txt", "text/plain") and not isinstance(found, Download)
    assert egnyte.calls == ["/pubapi/v1/fs-content/ids/file/id-a-txt"]
    assert await read(egnyte, items["folder:Docs"]) is None


async def test_a_newer_text_goes_to_those_who_can_read_it_now(egnyte: Egnyte) -> None:
    items, _ = await egnyte.full()
    item = items["file:id-a-txt"]
    del egnyte.folders["/Shared/Docs"]["files"]["id-a-txt"]
    egnyte.folder("/Shared/Other", reader="stan")
    egnyte.file("/Shared/Other", "a.txt", "secret")
    found = await read(egnyte, item)
    assert isinstance(found, Download)
    assert found[0] == b"secret" and {r.provider_id for r in found.access.readers} == {"1", "3"}
    egnyte.no_perms.add("/Shared/Other")
    found = await read(egnyte, item)
    assert isinstance(found, Download) and found.access == ItemAccess.unknown()
    entry = egnyte.folders["/Shared/Other"]["files"]["id-a-txt"]
    entry["name"] = "a.exe"
    assert await read(egnyte, item) is None
    egnyte.file("/Shared/Other", "a.txt", "secret", path="/Private/olga/a.txt")
    with pytest.raises(ConnectorContentError, match="shared"):
        await read(egnyte, item)
    del egnyte.folders["/Shared/Other"]["files"]["id-a-txt"]
    with pytest.raises(ConnectorContentError):
        await read(egnyte, item)


async def test_a_file_that_grew_or_is_gone(egnyte: Egnyte) -> None:
    items, _ = await egnyte.full()
    item = items["file:id-a-txt"]
    egnyte.credential = {**egnyte.credential, "max_file_size_mb": 1}
    egnyte.content["id-a-txt"] = b"x" * (1024 * 1024 + 1)
    assert await read(egnyte, item) is None
    del egnyte.content["id-a-txt"]
    with pytest.raises(ConnectorContentError):
        await read(egnyte, item)
    limit = httpx.Response(429, headers={"Retry-After": "900"})
    egnyte.replace["/pubapi/v1/fs-content/ids/file/id-a-txt"] = [limit]
    with pytest.raises(ConnectorRateLimitError):
        await read(egnyte, item)


# -- the picker ----------------------------------------------------------------------------------


async def test_folders_to_choose_from(egnyte: Egnyte) -> None:
    egnyte.file("/Shared", "loose.txt")
    found = await egnyte.adapter.discover_sources(decrypted_credential=egnyte.credential)
    assert [(s.provider_source_id, s.name) for s in found.sources] == [
        ("Docs", "Docs"),
        ("Other", "Other"),
    ]
    assert found.next_cursor is None
    egnyte.cap = 1
    page = await egnyte.adapter.discover_sources(
        decrypted_credential=egnyte.credential, query=" oth"
    )
    assert (page.sources, page.next_cursor) == ([], "1")
    page = await egnyte.adapter.discover_sources(
        decrypted_credential=egnyte.credential, query="oth", cursor="1"
    )
    assert [source.name for source in page.sources] == ["Other"]
    egnyte.replace["/pubapi/v1/fs/Shared"] = [httpx.Response(200, json={})]
    with pytest.raises(ConnectorProviderUnavailableError):
        await egnyte.adapter.discover_sources(decrypted_credential=egnyte.credential, cursor="2")


def test_the_sign_in_stays_on_the_host_of_the_customer() -> None:
    oauth = REGISTRATION.oauth
    assert oauth is not None and oauth.revoke_endpoint is not None
    for endpoint in (oauth.authorization_endpoint, oauth.token_endpoint, oauth.revoke_endpoint):
        resolved = oauth.resolve_endpoint(endpoint, {"domain": "acme"})
        assert resolved.startswith("https://acme.egnyte.com/")
