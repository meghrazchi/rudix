"""monday.com: client, settings, access, texts, members, sources, and downloads."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.monday import client as client_module
from app.domains.connectors.providers.monday import members as members_module
from app.domains.connectors.providers.monday.access import board_access, person
from app.domains.connectors.providers.monday.client import (
    MondayRefusedError,
    MondayTooHeavyError,
    is_file_url,
    monday_client,
)
from app.domains.connectors.providers.monday.config import parse_settings, require_boards
from app.domains.connectors.providers.monday.normalizer import (
    MAX_TEXT_CHARS,
    Scope,
    doc_text,
    file_records,
    item_record,
    item_text,
    number,
    optional_rows,
    rows,
    timestamp,
)
from app.domains.connectors.providers.monday.queries import DOC_ID
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.models.enums import ExternalItemVisibility
from tests.connector_contract import setup_problems, shared_state
from tests.connector_simulation.providers.monday import CLOSED, CONCEPT, SECRET, TEAM
from tests.test_connector_monday_fake import CONNECTION, ORG, Account, refusal

# -- client ------------------------------------------------------------------------------


async def ask(answer: httpx.Response | Exception) -> dict[str, Any]:
    def reply(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.monday.com/v2"
        assert request.headers["authorization"] == "Bearer placeholder"
        assert request.headers["api-version"] == "2026-10"
        if isinstance(answer, Exception):
            raise answer
        return answer

    credential = {"access_token": "placeholder"}
    async with monday_client(credential, httpx.MockTransport(reply)) as client:
        return await client.ask(DOC_ID, ids=["1"])


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (refusal("UNAUTHENTICATED"), ConnectorAuthError),
        (httpx.Response(401, json={}), ConnectorAuthError),
        (refusal("SOMETHING", status_code=401), ConnectorAuthError),
        (refusal("UserUnauthorizedException", 403), ConnectorPermissionError),
        (refusal("SOMETHING", status_code=403), ConnectorPermissionError),
        (refusal("maxComplexityExceeded"), MondayTooHeavyError),
        (refusal("CursorException"), MondayRefusedError),
        (refusal(""), MondayRefusedError),
        (httpx.Response(400, json={}), MondayRefusedError),
        (httpx.Response(302, headers={"location": "https://evil.test"}), "unavailable"),
        (httpx.Response(500, text="<html>"), "unavailable"),
        (httpx.Response(423, json={}), "unavailable"),
        (refusal("INTERNAL_SERVER_ERROR"), "unavailable"),
        (refusal("SOMETHING", status_code=502), "unavailable"),
        (httpx.Response(200, text="<html>"), "unavailable"),
        (httpx.Response(200, json=[]), "unavailable"),
        (httpx.Response(200, json={"data": None}), "unavailable"),
        (httpx.Response(200, json={"errors": ["odd"], "data": {}}), MondayRefusedError),
        (httpx.ReadTimeout("simulated"), "unavailable"),
    ],
)
async def test_every_refusal_has_its_error(answer: Any, error: Any) -> None:
    expected = ConnectorProviderUnavailableError if error == "unavailable" else error
    with pytest.raises(expected) as caught:
        await ask(answer)
    assert type(caught.value) is expected
    assert "placeholder" not in str(caught.value) and "simulated" not in str(caught.value)


async def test_a_file_that_is_missing_is_no_error() -> None:
    body = {**refusal("ASSET_UNAVAILABLE", status_code=500).json(), "data": {"docs": []}}
    assert await ask(httpx.Response(200, json=body)) == {"docs": []}


@pytest.mark.parametrize(
    ("answer", "wait"),
    [
        (refusal("COMPLEXITY_BUDGET_EXHAUSTED", retry_in_seconds=17), (17, 17)),
        (refusal("SOMETHING_NEW", retry_in_seconds=2.5), (3, 3)),
        (httpx.Response(429, headers={"retry-after": "44"}, json={}), (44, 44)),
        (refusal("maxConcurrencyExceeded"), (60, 60)),
        (refusal("DAILY_LIMIT_EXCEEDED"), (1, 86_460)),
    ],
)
async def test_limits_say_how_long_to_wait(answer: Any, wait: tuple[int, int]) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(answer)
    assert caught.value.retry_after_seconds is not None
    assert wait[0] <= caught.value.retry_after_seconds <= wait[1]


async def test_an_endless_answer_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_ANSWER_BYTES", 5)
    with pytest.raises(MondayTooHeavyError):
        await ask(httpx.Response(200, json={"data": {}}))


async def test_a_missing_sign_in_sends_nothing() -> None:
    with pytest.raises(ConnectorAuthError):
        async with monday_client({}):
            pass


@pytest.mark.parametrize(
    ("url", "good"),
    [
        ("https://files.monday.com/a", True),
        ("https://prod-files.s3.amazonaws.com:443/a?X-Amz-Signature=1", True),
        ("http://files.monday.com/a", False),
        ("https://files.monday.com:8443/a", False),
        ("https://files.monday.com:odd/a", False),
        ("https://user@files.monday.com/a", False),
        ("https://monday.com.evil.test/a", False),
        ("https://169.254.169.254/latest", False),
        ("https://evilmonday.com/a", False),
        ("", False),
    ],
)
def test_files_come_from_known_hosts_only(url: str, good: bool) -> None:
    assert is_file_url(url) is good


# -- settings ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        {"board_ids": "1"},
        {"board_ids": ["1) { id } }"]},
        {"file_types": "pdf"},
        {"file_types": ["exe"]},
        {"max_file_size_mb": "9"},
        {"max_file_size_mb": 101},
    ],
)
def test_bad_settings_stop_the_run(bad: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError, match="not valid"):
        parse_settings(bad)


def test_boards_must_be_chosen() -> None:
    for ids in ([], [str(one) for one in range(101)]):
        with pytest.raises(ConnectorPermissionError, match="Choose"):
            require_boards(parse_settings({"board_ids": ids}))
    settings = parse_settings({"board_ids": ["10", "9", "9"]})
    assert require_boards(settings).board_ids == ("9", "10")
    assert parse_settings({"board_ids": ["10"]}, source_id="7").board_ids == ("7",)


def test_setup_and_memory_follow_the_rules() -> None:
    from app.domains.connectors.providers.monday.registration import REGISTRATION

    adapter = Account().adapter
    assert setup_problems(REGISTRATION, adapter) == []
    assert shared_state(adapter) == []


# -- access ------------------------------------------------------------------------------


def user(user_id: str, **more: Any) -> dict[str, Any]:
    known = {"id": user_id, "email": f"{user_id}@example.test", "status": "ACTIVE"}
    return {**known, "is_email_confirmed": True, **more}


STANDARD = {"account": {"tier": "standard", "is_during_trial": False}}
PRO = {"account": {"tier": "pro", "is_during_trial": False}}


def board(**more: Any) -> dict[str, Any]:
    known = {"id": "1", "state": "active", "type": "board", "board_kind": "private"}
    people = {"owners": [user("1")], "subscribers": [user("2")]}
    teams = {"team_owners": [{"id": "8"}], "team_subscribers": [{"id": "9"}]}
    return {**known, "workspace_id": None, **people, **teams, **more}


def readers(access: ItemAccess) -> set[str]:
    assert access.mode is ItemAccessMode.restricted
    return {reader.provider_id for reader in access.readers}


ALL = {"1", "2", "team:8", "team:9", "everyone"}


def seen(me: Any = STANDARD, nothing_hidden: bool = False, **more: Any) -> ItemAccess:
    return board_access(board(**more), me, nothing_hidden=nothing_hidden)


def test_boards_by_invitation() -> None:
    for kind in ("private", "share"):
        assert readers(seen(board_kind=kind)) == {"1", "2", "team:8", "team:9"}
    assert "everyone" in readers(seen(team_subscribers=[{"id": "-1"}]))


@pytest.mark.parametrize("number", [None, "-1", -1])
def test_main_boards_of_the_main_workspace_are_open_to_all_but_guests(number: Any) -> None:
    assert readers(seen(board_kind="public", workspace_id=number)) == ALL


def test_main_boards_follow_their_workspace() -> None:
    def within(kind: Any) -> ItemAccess:
        return seen(board_kind="public", workspace_id="7", workspace=kind)

    assert readers(within({"kind": "open"})) == ALL
    assert readers(within({"kind": "closed"})) == {"1", "2", "team:8", "team:9", "workspace:7"}
    for unclear in (None, {}, {"kind": "template"}):
        assert within(unclear) == ItemAccess.unknown()


def test_an_incomplete_answer_opens_nothing() -> None:
    assert seen(board_kind="new kind") == ItemAccess.unknown()
    assert seen(owners=None) == ItemAccess.unknown()
    assert seen(subscribers=None) == ItemAccess.unknown()
    lacking = board(board_kind="public")
    del lacking["workspace_id"]
    assert board_access(lacking, STANDARD, nothing_hidden=False) == ItemAccess.unknown()


@pytest.mark.parametrize(
    "me",
    [
        PRO,
        {"account": {"tier": "standard", "is_during_trial": True}},
        {"account": {"tier": None, "is_during_trial": False}},
        {"account": None},
        None,
    ],
)
def test_where_columns_can_be_hidden_only_owners_read(me: Any) -> None:
    for kind in ("private", "public"):
        assert readers(seen(me, board_kind=kind)) == {"1", "team:8"}
    assert readers(seen(me, nothing_hidden=True, board_kind="public")) == ALL
    assert readers(seen(me, type="document")) == {"1", "2", "team:8", "team:9"}


def test_only_active_people_with_confirmed_addresses() -> None:
    assert person(user("1")) == AccessPrincipal.user("1", "1@example.test")
    assert person(user("1", is_email_confirmed=False)) == AccessPrincipal.user("1")
    assert person(user("1", email=None)) == AccessPrincipal.user("1")
    assert person(user("1", email="x" * 321)) == AccessPrincipal.user("1")
    assert person(user("1", status="INACTIVE")) is None
    assert person(user("")) is None
    assert person(None) is None


# -- texts -------------------------------------------------------------------------------


def value(title: str, text: Any, kind: str = "text", column: str = "a") -> dict[str, Any]:
    return {"id": column, "type": kind, "text": text, "column": {"title": title}}


ITEM = {
    "id": "5",
    "name": "Offer",
    "url": "https://team.monday.com/boards/1/pulses/5",
    "updated_at": "2026-05-01T10:00:00",
    "board": {"id": "1", "name": "Deals"},
    "group": {"title": "May"},
    "column_values": [
        value("Status", "Sent", "status"),
        value("Owner", "Ann", column="b"),
        value("Owner", "Ben", column="c"),
        value("Board", "Oak", column="d"),
        value("Linked", "Item of another board", "mirror"),
        value("Empty", None),
        {"id": "e", "type": "text", "text": "No title", "column": None},
    ],
    "subitems": [
        {"id": "12", "name": "Second", "column_values": [value("Hours", "3")]},
        {"id": "9", "name": "First", "column_values": []},
    ],
    "updates": [
        {
            "id": "21",
            "text_body": "Fine",
            "created_at": "2026-05-02T10:00:00Z",
            "creator": {"name": "Ben"},
            "replies": [{"id": "22", "text_body": "Thanks", "created_at": None, "creator": None}],
        }
    ],
}


def test_the_text_of_an_item() -> None:
    assert item_text(ITEM) == (
        "Offer\n\n"
        "Board: Deals\nGroup: May\nBoard (column): Oak\nOwner: Ann; Ben\nStatus: Sent\n"
        "e: No title\n\n"
        "Subitems:\n- First\n- Second (Hours: 3)\n\n"
        "Unknown author (1970-01-01 00:00 UTC):\nThanks\n\n"
        "Ben (2026-05-02 10:00 UTC):\nFine\n"
    )


def test_the_order_of_the_answer_does_not_change_the_text() -> None:
    turned = {**ITEM}
    for name in ("subitems", "updates"):
        turned[name] = list(reversed(ITEM[name]))  # type: ignore[call-overload]
    turned["column_values"] = sorted(ITEM["column_values"], key=str)  # type: ignore[call-overload]
    assert item_text(turned) == item_text(ITEM)


def test_long_texts_are_cut() -> None:
    text = doc_text("Doc", "x" * (MAX_TEXT_CHARS + 1))
    assert len(text) < MAX_TEXT_CHARS + 20 and text.endswith("[truncated]\n")


def test_signed_picture_addresses_are_not_in_the_text() -> None:
    assert doc_text("Doc", "a ![chart](https://x.test/a?signature=1) b") == "Doc\n\na chart b\n"


SCOPE = Scope(ORG, CONNECTION)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "url", ["https://evil.test/a", "http://team.monday.com/a", "https://[", None, "javascript:1"]
)
def test_links_lead_to_monday_only(url: Any) -> None:
    record = item_record(SCOPE, {**ITEM, "url": url}, "text", ItemAccess.unknown())
    assert record.source_url == "https://monday.com/"
    assert record.visibility is ExternalItemVisibility.restricted


def test_files_of_comments_and_replies_once() -> None:
    def asset(asset_id: str, name: str = "a.pdf", size: Any = 10) -> dict[str, Any]:
        return {"id": asset_id, "name": name, "file_size": size}

    item = {
        "id": "5",
        "assets": [asset("1"), asset("2", "a.exe"), asset("3", size=None), asset("4", ".pdf")],
        "updates": [{"assets": [asset("1"), asset("6")], "replies": [{"assets": [asset("7")]}]}],
    }
    found = file_records(SCOPE, parse_settings({}), item, ItemAccess.unknown())
    assert [record.provider_item_id for record in found] == ["file:1", "file:6", "file:7"]
    assert {record.provider_parent_id for record in found} == {"item:5"}


def test_incomplete_answers_are_noticed() -> None:
    for odd in (None, "", "1; 2", -1):
        with pytest.raises(ConnectorProviderUnavailableError):
            number(odd)
    with pytest.raises(ConnectorProviderUnavailableError):
        rows({"boards": None}, "boards")
    assert rows({"boards": [None, {"id": "1"}]}, "boards") == [{"id": "1"}]
    assert optional_rows({}, "updates") == []
    assert timestamp("2026-05-01 10:00:00 UTC") == timestamp("2026-05-01T10:00:00Z")


# -- members -----------------------------------------------------------------------------


async def members(account: Account, *group_ids: str) -> dict[str, set[str]]:
    found = await account.adapter.fetch_group_members(
        group_ids=group_ids, decrypted_credential=account.credential
    )
    return {group.group_id: {reader.provider_id for reader in group.members} for group in found}


async def test_members_of_teams_and_workspaces() -> None:
    account = Account()
    found = await members(account, f"team:{TEAM}", f"workspace:{CLOSED}", "team:404", "odd:1", "x")
    assert found == {f"team:{TEAM}": {"14"}, f"workspace:{CLOSED}": {"13", "14"}, "team:404": set()}
    assert account.names().count("TeamPeople") == 2, "a known team is not read again"
    assert await members(account) == {}


async def test_everybody_is_read_page_by_page(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    first = [user(str(one)) for one in range(1, 201)]
    pages = [{"data": {"users": first}}, {"data": {"users": [user("201"), None]}}]
    account.instead["Everyone"] = [httpx.Response(200, json=page) for page in pages]
    assert len((await members(account, "everyone"))["everyone"]) == 201
    assert [given["page"] for given in account.variables("Everyone")] == [1, 2]
    monkeypatch.setattr(members_module, "MAX_PAGES", 1)
    account.instead["Everyone"] = [httpx.Response(200, json=pages[0])]
    with pytest.raises(ConnectorProviderUnavailableError):
        await members(account, "everyone")


async def test_a_group_that_cannot_be_read_is_left_out() -> None:
    account = Account()
    account.instead["WorkspacePeople"] = [refusal("USER_ACCESS_DENIED")]
    found = await members(account, f"workspace:{CLOSED}", f"team:{TEAM}")
    assert found == {f"team:{TEAM}": {"14"}}
    account.twist["TeamPeople"] = lambda data: data["teams"][0].update(users=None)
    with pytest.raises(ConnectorProviderUnavailableError):
        await members(account, f"team:{TEAM}")


# -- sources -----------------------------------------------------------------------------


async def test_boards_and_docs_to_choose_from() -> None:
    account = Account()
    account.service.boards["1003"]["type"] = "custom_object"

    async def page(**more: Any) -> Any:
        return await account.adapter.discover_sources(
            decrypted_credential=account.credential, **more
        )

    first = await page(page_size=3)
    assert [(source.provider_source_id, source.source_type) for source in first.sources] == [
        ("1001", "board"),
        ("1002", "board"),
    ]
    second = await page(page_size=3, cursor=first.next_cursor)
    assert [source.source_type for source in second.sources] == ["board", "doc"]
    assert second.next_cursor is None
    found = await page(query=" deals ")
    assert [source.name for source in found.sources] == ["Deals alpha"]
    account.service.boards["1003"]["type"] = "board"
    assert "Handbook alpha (HR)" in [source.name for source in (await page()).sources]


# -- downloads ---------------------------------------------------------------------------


async def test_downloads_of_items_docs_and_files() -> None:
    account = Account()
    service = account.service
    content, name, mime = await account.download(f"item:{service.first}") or (b"", "", "")
    assert b"In May alpha" in content and b"Invite guests" in content
    assert (name, mime) == ("Launch plan alpha.txt", "text/plain")
    assert "sell more alpha" in await account.text(f"doc:{CONCEPT}")
    assert await account.download(f"file:{service.file}") == (
        b"Coffee 3 EUR alpha",
        "Prices.txt",
        "text/plain",
    )
    assert "authorization" not in account.calls[-1].headers
    for odd in ("item:", "item:1 or 2", "folder:1", "x"):
        assert await account.download(odd) is None


async def test_downloads_of_what_is_gone_or_elsewhere() -> None:
    account = Account()
    service = account.service
    service.items[service.first]["state"] = "archived"
    service.items[service.second]["board"] = SECRET
    for item_id in ("item:404", "doc:404", "file:404", f"item:{service.first}"):
        with pytest.raises(ConnectorContentError, match="no longer exists"):
            await account.download(item_id)
    with pytest.raises(ConnectorContentError, match="another board"):
        await account.download(f"item:{service.second}")


async def test_a_doc_that_cannot_be_exported() -> None:
    account = Account()
    account.service.texts[CONCEPT]["markdown"] = None
    with pytest.raises(ConnectorContentError, match="cannot export"):
        await account.download(f"doc:{CONCEPT}")
    account.twist["DocText"] = lambda data: data.clear()
    with pytest.raises(ConnectorProviderUnavailableError):
        await account.download(f"doc:{CONCEPT}")


async def test_files_that_cannot_be_downloaded() -> None:
    account = Account(max_file_size_mb=1)
    file_id = f"file:{account.service.file}"
    asset = account.service.assets[account.service.file]
    account.instead["file"] = [httpx.Response(200, content=b"x" * (1024 * 1024 + 1))]
    assert await account.download(file_id) is None
    for status in (302, 403, 404):
        account.instead["file"] = [httpx.Response(status, headers={"location": "https://evil"})]
        with pytest.raises(ConnectorContentError):
            await account.download(file_id)
    for trouble in (httpx.Response(503), httpx.Response(429), httpx.ReadTimeout("simulated")):
        account.instead["file"] = [trouble]
        with pytest.raises(ConnectorProviderUnavailableError):
            await account.download(file_id)
    count = len(account.calls)
    asset["public_url"] = "https://evil.test/a"
    with pytest.raises(ConnectorContentError, match="unexpected address"):
        await account.download(file_id)
    assert len(account.calls) == count + 1, "nothing was sent to the other host"
    asset["name"] = "Prices.exe"
    assert await account.download(file_id) is None
