"""Basecamp: what a pass lists, who may read it, and how it goes on."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.domains.connectors.providers.basecamp.access import members, parse_group
from app.domains.connectors.providers.basecamp.config import parse_settings
from app.domains.connectors.providers.basecamp.normalizer import html_text, moment, title_of
from app.domains.connectors.providers.basecamp.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.test_connector_basecamp_support import (
    API,
    CONNECTION,
    ORG,
    Fake,
    comment,
    credential,
    project,
    row,
)

TEAM = ["team:900:77"]
ALL = ["all:900:77", *TEAM]


def readers(item: Any) -> list[str]:
    return [reader.provider_id for reader in item.access.readers]


async def test_contract() -> None:
    assert PROVIDER_KEY == "basecamp" and ADAPTER.listing_may_omit
    await run_adapter_contract_suite(
        Fake().adapter, organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )


async def test_every_kind_with_its_text_and_stable_hashes() -> None:
    fake = Fake()
    fake.items["Document"] = [row("Document", 2, app_url="https://app.basecamp.com/900/x/2")]
    fake.items["Todo"] = [
        row("Todo", 3, completed=True, due_on="2026-06-01", assignees=[{"name": "Bo"}, "x"])
    ]
    fake.items["Upload"] = [row("Upload", 4)]
    fake.items["Message"] = [row("Message", 1, comments_count=2)]
    fake.comments[1] = [comment(10), comment(11, status="trashed", content="Gone")]

    items = await fake.listed()

    assert [item.provider_item_id for item in items] == [
        "message:900:77:1",
        "document:900:77:2",
        "todo:900:77:3",
        "upload:900:77:4",
    ]
    assert [item.item_type.value for item in items] == [
        "thread",
        "wiki_page",
        "issue",
        "cloud_file",
    ]
    assert items[0].source_url == "https://3.basecamp.com/900/buckets/77/messages/1"
    assert items[1].source_url == "https://app.basecamp.com/900/x/2"
    assert {tuple(readers(item)) for item in items} == {tuple(TEAM)}
    todo = await fake.adapter.download_file_content(
        provider_item_id="todo:900:77:3", mime_type=None, decrypted_credential=credential()
    )
    assert todo is not None
    text = todo[0].decode()
    for part in ("Project: Laptop", "List: Launch", "State: completed", "Assigned to: Bo", "Do it"):
        assert part in text
    assert [item.content_hash for item in await fake.listed()] == [
        item.content_hash for item in items
    ]
    message = await fake.adapter.download_file_content(
        provider_item_id="message:900:77:1", mime_type=None, decrypted_credential=credential()
    )
    assert message is not None
    assert "Hello\nworld & all" in message[0].decode()
    assert "Ann (2026-05-02 10:00 UTC):\nAgreed" in message[0].decode()
    assert "Gone" not in message[0].decode()


async def test_only_get_requests_with_the_token_and_a_contact() -> None:
    fake = Fake()
    await fake.listed()
    for request in fake.requests:
        assert request.method == "GET"
        assert request.headers["authorization"] == "Bearer placeholder-token"
        assert request.headers["user-agent"].startswith("Rudix-Connector (http")


@pytest.mark.parametrize(
    ("item", "said", "expected"),
    [
        (True, [], ALL),
        (True, [True], ALL),
        (True, [True, False], TEAM),
        (True, [None], TEAM),
        (False, [True], TEAM),
        (None, [], TEAM),
        ("true", [], TEAM),
    ],
)
async def test_clients_only_read_what_is_shown_to_them(
    item: object, said: list[object], expected: list[str]
) -> None:
    fake = Fake()
    shown = row("Message", 1, visible_to_clients=item, comments_count=len(said))
    if item is None:
        del shown["visible_to_clients"]
    fake.items["Message"] = [shown]
    fake.comments[1] = [comment(n, visible_to_clients=value) for n, value in enumerate(said)]

    (found,) = await fake.listed()

    assert readers(found) == expected


async def test_rows_that_are_not_synced() -> None:
    fake = Fake()
    fake.items["Message"] = [
        row("Message", 1, status="archived"),
        row("Message", 2, status="trashed"),
        row("Message", 3, status="drafted"),
        row("Message", 4, bucket={"id": 78}),
        row("Message", 5, parent={"type": "Chat::Transcript"}),
        row("Message", 6, type="Chat::Lines::Text"),
        {"status": "active"},
    ]
    fake.items["Upload"] = [
        row("Upload", 7, filename="film.mp4"),
        row("Upload", 8, byte_size=0),
        row("Upload", 9, byte_size=50_000_000),
        row("Upload", 10, filename=".txt"),
    ]

    assert await fake.listed() == []


async def test_a_short_list_row_is_read_by_id() -> None:
    fake = Fake()
    short = row("Message", 1)
    del short["content"]
    fake.items["Message"] = [short]
    fake.answers["/messages/1.json"] = row("Message", 1, content="Whole text")

    (found,) = await fake.listed()

    assert "/900/buckets/77/messages/1.json" in fake.paths()
    assert found.title == "Message 1"
    fake.answers["/messages/1.json"] = row("Message", 1, status="trashed")
    assert await fake.listed() == []


async def test_switched_off_tools_and_settings_are_not_read() -> None:
    fake = Fake()
    fake.projects = [project(dock=[{"name": "message_board", "enabled": False}, "odd"])]
    assert await fake.listed() == []
    assert fake.paths() == ["/900/projects.json"]

    fake = Fake()
    await fake.listed(include_messages=False, include_todos=False, include_files=False)
    kinds = [request.url.params.get("type") for request in fake.requests]
    assert [kind for kind in kinds if kind] == ["Document"]

    fake = Fake()
    fake.items["Message"] = [row("Message", 1, comments_count=1)]
    await fake.listed(include_comments=False)
    assert not [path for path in fake.paths() if path.endswith("comments.json")]


async def test_pages_of_a_list_and_of_a_batch() -> None:
    fake = Fake()
    fake.items["Message"] = [row("Message", number, comments_count=1) for number in range(1, 31)]
    first = await fake.adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=str(uuid4()),
        provider_source_id="900/77",
        decrypted_credential=credential(),
        cursor={},
        page_size=50,
    )
    assert len(first.items) == 20 and first.next_cursor is not None
    assert first.next_cursor["skip"] == 20
    assert len(await fake.listed()) == 30
    # A page stops early rather than pass Basecamp's limit: here every item costs two calls.
    fake = Fake()
    whole = [row("Message", number, comments_count=1) for number in range(1, 31)]
    fake.items["Message"] = [{k: v for k, v in item.items() if k != "content"} for item in whole]
    for item in whole:
        fake.answers[f"/messages/{item['id']}.json"] = item
    page = await fake.adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor={},
        page_size=50,
    )
    assert len(fake.requests) <= 27 and len(page.items) == 12
    assert page.next_cursor is not None and page.next_cursor["skip"] == 12


async def test_the_next_page_address_is_followed_and_checked() -> None:
    fake = Fake()
    address = f"{API}/projects/recordings.json?type=Message&page=2"

    def pages(link: str) -> Any:
        import httpx

        return httpx.Response(
            200, json=[row("Message", 1)], headers={"Link": f'<{link}>; rel="next"'}
        )

    fake.answers["/list/Message"] = pages(address)
    first = await fake.adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor={},
        page_size=1,
    )
    assert first.next_cursor is not None and first.next_cursor["at"] == address
    for hostile in (
        "https://evil.example.test/900/x",
        "http://3.basecampapi.com/900/x",
        "https://3.basecampapi.com/901/x",
        "https://user@3.basecampapi.com/900/x",
        "https://3.basecampapi.com:8443/900/x",
        "https://3.basecampapi.com/900/../901/x",
        "https://3.basecampapi.com:bad/900/x",
    ):
        fake.requests.clear()
        fake.answers["/list/Message"] = pages(hostile)
        with pytest.raises(ConnectorProviderUnavailableError):
            await fake.listed()
        assert all(request.url.host == "3.basecampapi.com" for request in fake.requests)


async def test_a_delta_reads_all_and_then_asks_for_a_full_pass() -> None:
    fake = Fake()
    cursor: dict = {"mode": "full"}
    found: list[str] = []
    while True:
        page = await fake.adapter.delta_sync(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential(),
            cursor=cursor,
            page_size=10,
        )
        found += [item.provider_item_id for item in page.items]
        if not page.has_more:
            break
        assert not page.full_pass_needed and page.next_cursor is not None
        cursor = page.next_cursor
    assert found == ["message:900:77:1"] and page.full_pass_needed


async def test_nothing_readable_ends_the_run_and_removes_nothing() -> None:
    import httpx

    fake = Fake()
    fake.projects = [project(id=5), project(status="trashed")]
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await fake.listed()
    fake.projects = [project()]
    for kind in ("Message", "Document", "Todo", "Upload"):
        fake.answers[f"/list/{kind}"] = httpx.Response(403)
    with pytest.raises(ConnectorPermissionError, match="does not hand out"):
        await fake.listed()
    fake.answers = {"/projects.json": httpx.Response(403)}
    with pytest.raises(ConnectorPermissionError):
        await fake.listed()
    fake.answers = {}
    fake.projects = [project(dock=None)]
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.listed()


async def test_one_refused_list_or_item_is_passed_over() -> None:
    import httpx

    fake = Fake()
    fake.items["Message"] = [row("Message", 1, comments_count=1), row("Message", 2)]
    fake.answers["/recordings/1/comments.json"] = httpx.Response(404)
    fake.answers["/list/Document"] = httpx.Response(422)

    items = await fake.listed()

    assert [item.provider_item_id for item in items] == ["message:900:77:2"]


async def test_a_project_that_goes_away_during_the_pass_is_left() -> None:
    fake = Fake()
    fake.projects = [project(), project(id=78)]
    both = {"projects": ["900/77", "900/78"]}
    first = await fake.adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(**both),
        cursor={},
        page_size=10,
    )
    fake.projects = [project(id=78)]
    fake.requests.clear()
    await fake.adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(**both),
        cursor=first.next_cursor or {},
        page_size=10,
    )
    assert not [request for request in fake.requests if request.url.params.get("bucket") == "77"], (
        "reading a project that is not joined would join it"
    )


async def test_a_bad_cursor_address_is_not_called() -> None:
    fake = Fake()
    first = await fake.adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor={},
        page_size=10,
    )
    from app.domains.connectors.services.provider_adapter import ConnectorContentError

    cursor = {**(first.next_cursor or {}), "at": "https://evil.example.test/900/x"}
    with pytest.raises(ConnectorContentError):
        await fake.adapter.list_items(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential(),
            cursor=cursor,
            page_size=10,
        )


@pytest.mark.parametrize(
    "settings",
    [
        {"projects": []},
        {"projects": "900/77"},
        {"projects": ["900/x"]},
        {"projects": ["900/77", "901/78"]},
        {"projects": [f"900/{number}" for number in range(101)]},
        {"file_types": ["exe"]},
        {"file_types": "pdf"},
        {"max_file_size_mb": 101},
        {"max_file_size_mb": "5"},
    ],
)
async def test_bad_settings_end_the_run(settings: dict[str, Any]) -> None:
    fake = Fake()
    with pytest.raises(ConnectorPermissionError):
        await fake.listed(**settings)
    assert fake.requests == []


def test_small_functions() -> None:
    assert parse_settings({}).account == ""
    assert html_text(None) == ""
    assert html_text("a < b <br/> <ul><li>c</li></ul> <>d") == "a < b\nc\nd"
    assert html_text("<" * 100_000).startswith("<<")
    # Python refuses to read a number this long, and half a character cannot be stored.
    assert html_text("&#" + "9" * 5000 + "; end").endswith("\N{REPLACEMENT CHARACTER} end")
    assert html_text("a\ud800b") == "a?b"
    assert title_of({"content": "Keep <b> as written"}) == "Keep <b> as written"
    assert title_of({}) == "Untitled"
    assert moment("nonsense").year == 1970
    assert moment("2026-01-01T00:00:00").tzinfo is not None
    assert moment("0001-01-01T00:00:00+14:00").year == 1970
    assert parse_group("all:1:2") == ("all", "1", "2")
    assert parse_group("workspace:1") is None
    people = [
        {"id": 1, "personable_type": "User", "client": False},
        {"id": 2, "personable_type": "User", "client": True},
        {"id": 3, "personable_type": "User"},
        {"id": 4, "personable_type": "Tombstone", "client": False},
        {"id": 5, "client": False},
        {"id": "6", "personable_type": "User", "client": False},
    ]
    assert [p.provider_id for p in members("team", people)] == ["1"]
    assert [p.provider_id for p in members("all", people)] == ["1", "2", "3"]
    assert all(p.email is None for p in members("all", people))
