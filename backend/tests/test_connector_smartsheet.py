"""Smartsheet: passes, access, errors, and safety against the simulated account."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.smartsheet import passes, reader
from app.domains.connectors.providers.smartsheet.access import member, sheet_access
from app.domains.connectors.providers.smartsheet.adapter import SmartsheetConnectorAdapter
from app.domains.connectors.providers.smartsheet.config import parse_settings, region_of
from app.domains.connectors.providers.smartsheet.registration import REGISTRATION
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    DeltaPage,
    Download,
)
from tests.connector_simulation.providers.smartsheet import (
    BUDGET,
    PLAN,
    TEAM,
    VENDORS,
    WS,
    Smartsheet,
)
from tests.connector_simulation.wire import Call

_FIRST = f"rows:{PLAN}:7001"


class Account:
    """The adapter in front of the simulated account, without the engine."""

    def __init__(self) -> None:
        self.service = Smartsheet("alpha")
        self.service.auth.access = "access-alpha-1-end"
        self.calls: list[Call] = []
        # path ending -> answer in place of the simulated one
        self.faults: dict[str, Callable[[], httpx.Response]] = {}
        self.adapter = SmartsheetConnectorAdapter(transport=httpx.MockTransport(self._answer))
        self.credential: dict[str, Any] = {
            "access_token": self.service.auth.access,
            "region": "com",
            "sources": list(self.service.settings["sources"]),
            "connection_scope": "one",
        }
        self.ids = {
            "organization_id": str(uuid4()),
            "connection_id": str(uuid4()),
            "external_source_id": None,
            "provider_source_id": None,
        }

    def _answer(self, request: httpx.Request) -> httpx.Response:
        request.read()
        call = Call.of(request)
        self.calls.append(call)
        for ending, fault in self.faults.items():
            if call.path.endswith(ending):
                return fault()
        return self.service.answer(call)

    def fail(self, ending: str, status: int, code: int = 0, **more: Any) -> None:
        self.faults[ending] = lambda: httpx.Response(status, json={"errorCode": code}, **more)

    async def page(self, cursor: dict) -> Any:
        return await self.adapter.list_items(
            **self.ids, decrypted_credential=self.credential, cursor=cursor, page_size=100
        )

    async def full(self) -> tuple[dict[str, Any], dict]:
        items: dict[str, Any] = {}
        cursor: dict = {}
        for _ in range(50):
            page = await self.page(json.loads(json.dumps(cursor)))
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, cursor
            cursor = page.next_cursor
        raise AssertionError("no end")

    async def delta(self, cursor: dict) -> tuple[dict[str, Any], DeltaPage, dict]:
        found: dict[str, Any] = {}
        for _ in range(50):
            page = await self.adapter.delta_sync(
                **self.ids,
                decrypted_credential=self.credential,
                cursor=json.loads(json.dumps(cursor)),
                page_size=100,
            )
            found.update({entry.provider_item_id: entry for entry in page.items})
            cursor = page.next_cursor or cursor
            if not page.has_more:
                return found, page, cursor
        raise AssertionError("no end")

    async def text(self, item_id: str) -> str:
        content = await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=self.credential
        )
        assert content is not None
        return content[0].decode()


def readers(access: ItemAccess) -> set[str]:
    return {reader.email or f"{reader.kind}:{reader.provider_id}" for reader in access.readers}


async def test_adapter_contract() -> None:
    account = Account()
    await run_adapter_contract_suite(
        account.adapter,
        organization_id=account.ids["organization_id"],
        connection_id=account.ids["connection_id"],
        credential=account.credential,
    )


async def test_a_full_pass_reads_every_sheet_with_rows_comments_and_files() -> None:
    account = Account()
    found, cursor = await account.full()
    assert set(found) == set(account.service.expected)
    kept = json.dumps(cursor)
    assert "alpha" not in kept and "example.test" not in kept, "no text or people in a cursor"
    again, _ = await account.full()
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in found.items()
    }
    assert await account.page(cursor) == type(await account.page(cursor))(items=[])
    text = await account.text(_FIRST)
    assert text.startswith("Plan alpha\n\nRow: Launch alpha\nStatus: Open\n")
    assert "Olga (" in text and "Date is fixed alpha" in text
    assert "Row: Invite guests alpha\nUnder: Launch alpha" in text
    assert found[_FIRST].source_url.endswith("?rowId=7001")
    assert found[_FIRST].access.mode == "restricted"
    assert readers(found[_FIRST].access) == {
        *(account.service.person(n) for n in ("olga", "vera", "pat")),
        f"group:{TEAM}",
    }
    assert "Secret" not in str([item.title for item in found.values()])
    assert all(call.host in {"api.smartsheet.com", "s3.amazonaws.com"} for call in account.calls)


async def test_listed_text_is_kept_per_connection_and_read_again_with_readers() -> None:
    account = Account()
    found, _ = await account.full()
    count = len(account.calls)
    first = await account.adapter.download_file_content(
        provider_item_id=_FIRST, mime_type=None, decrypted_credential=account.credential
    )
    assert len(account.calls) == count and not isinstance(first, Download)
    again = await account.adapter.download_file_content(
        provider_item_id=_FIRST, mime_type=None, decrypted_credential=account.credential
    )
    assert isinstance(again, Download) and again[0] == first[0] if first else False
    assert isinstance(again, Download)
    assert again.access == found[_FIRST].access
    count = len(account.calls)
    account.credential["connection_scope"] = "two"
    assert "Coffee" in await account.text(f"file:{PLAN}:{account.service.price}")
    await account.text(f"sheet:{VENDORS}")
    assert len(account.calls) > count
    file_calls = [c for c in account.calls if c.host == "s3.amazonaws.com"]
    assert file_calls and not any("authorization" in c.headers for c in file_calls)


async def test_changes_and_deletions_without_a_change_feed() -> None:
    account = Account()
    _, cursor = await account.full()
    found, page, done = await account.delta(cursor)
    assert not page.full_pass_needed and not any(e.is_deleted for e in found.values())

    account.service.edit()
    account.service.delete()
    found, _, done = await account.delta(done)
    assert {i for i, e in found.items() if e.is_deleted} == {
        f"sheet:{BUDGET}",
        f"rows:{BUDGET}:7005",
    }
    assert "Postponed" in await account.text(_FIRST)

    account.service.sheets[PLAN]["rows"].clear()
    account.service.sheets[PLAN]["attachments"].clear()
    found, _, done = await account.delta(done)
    assert {i for i, e in found.items() if e.is_deleted} == {
        _FIRST,
        f"file:{PLAN}:{account.service.price}",
    }

    account.credential["sources"] = [f"sheet:{VENDORS}"]
    found, _, done = await account.delta(done)
    assert [i for i, e in found.items() if e.is_deleted] == [f"sheet:{PLAN}"]
    assert set(done["known"]) == {str(VENDORS)}


async def test_many_removals_at_once_ask_for_a_full_pass_instead() -> None:
    account = Account()
    _, cursor = await account.full()
    cursor["known"]["999"] = [f"r{n}" for n in range(30)]
    found, page, _ = await account.delta(cursor)
    assert page.full_pass_needed and not any(entry.is_deleted for entry in found.values())


async def test_too_many_items_to_remember(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    monkeypatch.setattr(passes, "MAX_KNOWN", 3)
    _, cursor = await account.full()
    assert cursor["partial"]
    assert (await account.delta(cursor))[1].full_pass_needed
    del cursor["partial"]
    found, page, done = await account.delta(cursor)
    assert page.full_pass_needed and done["partial"] and found
    assert (await account.delta({}))[1].full_pass_needed


async def test_one_source_runs_only_that_source() -> None:
    account = Account()
    account.ids["provider_source_id"] = f"sheet:{VENDORS}"
    account.ids["external_source_id"] = str(uuid4())
    found, _ = await account.full()
    assert set(found) == {f"sheet:{VENDORS}", f"rows:{VENDORS}:7007"}


async def test_sheets_and_workspaces_that_are_gone_are_left_out() -> None:
    account = Account()
    account.credential["sources"] = ["sheet:555", "workspace:556", f"workspace:{WS}"]
    account.fail(f"/sheets/{BUDGET}", 403, 1004)
    found, _ = await account.full()
    assert {i.split(":")[1] for i in found} == {str(PLAN)}
    account.faults = {}
    account.fail(f"/sheets/{PLAN}/discussions", 404, 1006)
    found, _ = await account.full()
    assert {i.split(":")[1] for i in found} == {str(BUDGET)}


async def test_folder_loops_and_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    loop = {"data": [{"id": 910, "resourceType": "folder"}, {"id": 1, "resourceType": "report"}]}
    account.faults["/folders/910/children"] = lambda: httpx.Response(200, json=loop)
    found, _ = await account.full()
    assert f"sheet:{PLAN}" in found
    account.faults["/folders/910/children"] = lambda: httpx.Response(200, json={"data": [{}]})
    with pytest.raises(ConnectorProviderUnavailableError, match="without id"):
        await account.full()
    monkeypatch.setattr(reader, "MAX_FOLDERS", 0)
    with pytest.raises(ConnectorProviderUnavailableError, match="too many folders"):
        await account.full()


@pytest.mark.parametrize(
    "answer",
    [
        {"rows": []},
        {"totalRowCount": 3, "rows": [{"id": 1}]},
        {"totalRowCount": 3},
        {"totalRowCount": 1, "rows": [{"cells": []}]},
    ],
)
async def test_an_incomplete_sheet_fails_the_pass(answer: dict) -> None:
    account = Account()
    account.faults[f"/sheets/{PLAN}"] = lambda: httpx.Response(200, json=answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await account.full()


async def test_a_sheet_with_endless_row_pages_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    monkeypatch.setattr(reader, "MAX_ROW_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="all rows"):
        await account.full()


async def test_shares_that_cannot_be_read_close_the_sheet() -> None:
    account = Account()
    account.fail("/shares", 403, 1004)
    found, _ = await account.full()
    assert {item.access.mode.value for item in found.values()} == {"unknown"}


async def test_files_that_cannot_be_used(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    item_id = f"file:{PLAN}:{account.service.price}"

    async def read() -> Any:
        return await account.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=account.credential
        )

    ticket = f"ticket.alpha.{account.service.price}"
    account.credential["max_file_size_mb"] = 1
    account.faults[ticket] = lambda: httpx.Response(200, content=b"x" * (1024 * 1024 + 1))
    assert await read() is None
    account.faults = {}
    account.service.sheets[PLAN]["attachments"][0]["name"] = "Prices.exe"
    assert await read() is None
    account.service.sheets[PLAN]["attachments"].clear()
    with pytest.raises(ConnectorContentError):
        await read()


@pytest.mark.parametrize("item_id", ["nonsense", "file:101", "sheet:../2"])
async def test_an_unknown_item_id_is_not_read(item_id: str) -> None:
    account = Account()
    assert (
        await account.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=account.credential
        )
        is None
    )
    assert not account.calls


async def test_text_of_something_gone() -> None:
    account = Account()
    for item_id in (f"rows:{PLAN}:9", "sheet:555"):
        with pytest.raises(ConnectorContentError, match="no longer"):
            await account.text(item_id)
    account.fail("/discussions", 403, 1004)
    with pytest.raises(ConnectorContentError, match="cannot be read"):
        await account.text(f"sheet:{VENDORS}")


async def test_odd_rows_links_and_files() -> None:
    account = Account()
    sheet = account.service.sheets[PLAN]
    sheet["permalink"] = "https://evil.example/sheets/x"
    sheet["attachments"].append({"id": 1, "name": "noextension", "attachmentType": "FILE"})
    found, _ = await account.full()
    assert found[f"sheet:{PLAN}"].source_url == "https://app.smartsheet.com/"
    assert f"file:{PLAN}:1" not in found
    sheet["permalink"] = "https://app.smartsheet.com/b/home?lx=abc"
    found, _ = await account.full()
    assert found[_FIRST].source_url == "https://app.smartsheet.com/b/home?lx=abc&rowId=7001"


async def test_changes_when_nothing_is_left_or_a_sheet_closes() -> None:
    account = Account()
    account.credential["sources"] = [f"workspace:{WS}"]
    account.faults[f"/workspaces/{WS}/children"] = lambda: httpx.Response(200, json={"data": []})
    _, cursor = await account.full()
    found, page, done = await account.delta(cursor)
    assert not found and not page.full_pass_needed
    account.credential["sources"] = [f"sheet:{VENDORS}", f"workspace:{WS}"]
    _, cursor = await account.full()
    account.fail(f"/sheets/{VENDORS}", 404, 1006)
    found, _, done = await account.delta(cursor)
    assert all(entry.is_deleted for entry in found.values()) and len(found) == 2
    assert done["known"] == {}


async def test_settings_leave_things_out() -> None:
    account = Account()
    account.credential |= {"include_discussions": False, "include_attachments": False}
    found, _ = await account.full()
    assert not any(i.startswith("file:") for i in found)
    assert "Date is fixed" not in await account.text(_FIRST)
    assert not any(c.path.endswith(("/discussions", "/attachments")) for c in account.calls)


async def test_group_members() -> None:
    account = Account()

    async def read(*groups: str) -> dict[str, set[str]]:
        result = await account.adapter.fetch_group_members(
            group_ids=list(groups), decrypted_credential=account.credential
        )
        return {g.group_id: {str(m.email) for m in g.members} for g in result}

    assert await read() == {} and not account.calls
    assert await read(str(TEAM), "4", "no/../id") == {
        str(TEAM): {account.service.person("gina")},
        "4": set(),
    }
    account.fail(f"/groups/{TEAM}", 403, 1004)
    assert await read(str(TEAM)) == {}
    account.faults = {f"/groups/{TEAM}": lambda: httpx.Response(200, json={})}
    with pytest.raises(ConnectorProviderUnavailableError):
        await read(str(TEAM))


async def test_sources_to_choose() -> None:
    account = Account()

    async def sources(query: str | None = None) -> list[str]:
        found: list[str] = []
        cursor = None
        for _ in range(10):
            page = await account.adapter.discover_sources(
                decrypted_credential=account.credential, query=query, cursor=cursor, page_size=2
            )
            found += [s.provider_source_id for s in page.sources]
            if (cursor := page.next_cursor) is None:
                return found
        raise AssertionError("no end")

    account.service.paging.cap = 1
    assert await sources() == [
        "workspace:900",
        "workspace:901",
        "sheet:101",
        "sheet:102",
        "sheet:103",
        "sheet:104",
    ]
    assert await sources("VEND") == ["sheet:103"]


def test_access_reads_every_kind_of_share() -> None:
    access = sheet_access(
        [
            {"type": "USER", "userId": 1, "email": "a@example.test"},
            {"type": "USER", "userId": 2},
            {"type": "USER", "email": "Guest@example.test"},
            {"type": "USER"},
            {"type": "GROUP", "groupId": 3},
            {"type": "GROUP"},
            {"type": "ROBOT", "userId": 4},
            {"type": "USER", "userId": True},
        ]
    )
    assert access == ItemAccess.restricted(
        [
            AccessPrincipal.user("1", "a@example.test"),
            AccessPrincipal.user("2"),
            AccessPrincipal.user("email:guest@example.test", "guest@example.test"),
            AccessPrincipal.group("3"),
        ]
    )
    assert sheet_access([]) == ItemAccess.restricted([])
    assert member({"email": "a@example.test"}) is None


def test_settings_and_region() -> None:
    assert region_of({}) == "com" and region_of({"region": " EU "}) == "eu"
    for credential in (
        {"region": "evil.example/#"},
        {"sources": "sheet:1"},
        {"sources": ["sheet:x"]},
        {"sources": [7]},
        {"max_file_size_mb": 0},
    ):
        with pytest.raises(ConnectorPermissionError):
            parse_settings(credential)
    oauth = REGISTRATION.oauth
    assert oauth is not None
    assert (
        oauth.resolve_endpoint(oauth.token_endpoint, {"region": "au"})
        == "https://api.smartsheet.au/2.0/token"
    )
    with pytest.raises(ValueError):
        oauth.resolve_endpoint(oauth.token_endpoint, {"region": "com.evil.example"})


async def test_the_region_picks_the_host_and_no_sources_or_token_is_refused() -> None:
    account = Account()
    account.credential["sources"] = []
    with pytest.raises(ConnectorPermissionError, match="at least one"):
        await account.page({})
    account.credential |= {"sources": [f"sheet:{PLAN}"], "region": "eu", "access_token": " "}
    with pytest.raises(ConnectorAuthError):
        await account.page({})
    account.credential["access_token"] = "placeholder"
    account.faults[""] = lambda: httpx.Response(404, json={})
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await account.full()
    assert {call.host for call in account.calls} == {"api.smartsheet.eu"}
