"""Basecamp: single items, groups, sources, linking, and what the client refuses."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.basecamp.client import user_agent
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
    MissingItem,
)
from tests.test_connector_basecamp_support import (
    API,
    Fake,
    comment,
    credential,
    person,
    project,
    row,
)


async def read(
    fake: Fake, item: str, *, listed: Any = None, **settings: Any
) -> tuple[bytes, str, str] | None:
    return await fake.adapter.download_file_content(
        provider_item_id=item,
        mime_type=None,
        decrypted_credential=credential(**settings),
        metadata=listed.metadata if listed else None,
    )


async def test_a_listed_text_is_handed_out_once() -> None:
    fake = Fake()
    (item,) = await fake.listed()
    fake.requests.clear()
    first = await read(fake, "message:900:77:1", listed=item)
    assert isinstance(first, Download) and fake.requests == []
    again = await read(fake, "message:900:77:1")
    assert again == first and fake.requests != []


async def test_a_text_from_before_another_listing_is_not_handed_out() -> None:
    fake = Fake()
    await fake.listed()
    fake.items["Message"] = [row("Message", 1, content="Newer", visible_to_clients=True)]
    # Another worker listed the newer text.
    (newer,) = await _same_account(fake).listed()
    found = await read(fake, "message:900:77:1", listed=newer)
    assert found is not None and b"Newer" in found[0]


def _same_account(fake: Fake) -> Fake:
    other = Fake()
    other.items = fake.items
    return other


async def test_a_long_text_is_read_again() -> None:
    fake = Fake()
    fake.items["Message"] = [row("Message", 1, content="x" * 300_000)]
    await fake.listed()
    fake.requests.clear()
    assert await read(fake, "message:900:77:1")
    assert fake.requests


async def test_a_download_shows_the_readers_of_now() -> None:
    fake = Fake()
    fake.items["Message"] = [row("Message", 1, visible_to_clients=True, comments_count=1)]
    fake.comments[1] = [comment(5)]
    found = await read(fake, "message:900:77:1")
    assert isinstance(found, Download)
    assert [r.provider_id for r in found.access.readers] == ["team:900:77"]
    assert found[1:] == ("Message 1.txt", "text/plain")


async def test_a_file_is_forwarded_without_the_token() -> None:
    fake = Fake()
    fake.items["Upload"] = [row("Upload", 4)]
    stored = "https://storage.3.basecamp.com/signed/abc"
    fake.answers["/buckets/77/uploads/4/download/a.txt"] = httpx.Response(
        302, headers={"location": stored}
    )
    fake.answers["/signed/abc"] = httpx.Response(200, content=b"bytes")

    found = await read(fake, "upload:900:77:4")

    assert found is not None and found[:3] == (b"bytes", "a.txt", "text/plain")
    last = fake.requests[-1]
    assert str(last.url) == stored and "authorization" not in last.headers
    assert last.headers["user-agent"] == user_agent()


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(302, headers={"location": "https://evil.example.test/a"}),
        httpx.Response(302, headers={"location": "http://storage.3.basecamp.com/a"}),
        httpx.Response(302, headers={"location": "https://basecamp.com.evil.test/a"}),
        httpx.Response(302, headers={"location": "https://x@storage.3.basecamp.com/a"}),
        httpx.Response(302, headers={"location": "https://storage.3.basecamp.com:8443/a"}),
        httpx.Response(302, headers={"location": f"{API}/buckets/77/uploads/4/download/a.txt"}),
        httpx.Response(403),
        httpx.Response(404),
    ],
)
async def test_a_file_that_is_not_handed_out(answer: httpx.Response) -> None:
    fake = Fake()
    fake.items["Upload"] = [row("Upload", 4)]
    fake.answers["/buckets/77/uploads/4/download/a.txt"] = answer
    with pytest.raises(ConnectorContentError):
        await read(fake, "upload:900:77:4")
    assert all(request.url.host.endswith("basecampapi.com") for request in fake.requests)


async def test_the_file_host_may_refuse_without_ending_the_sign_in() -> None:
    fake = Fake()
    fake.items["Upload"] = [row("Upload", 4)]
    fake.answers["/buckets/77/uploads/4/download/a.txt"] = httpx.Response(
        302, headers={"location": "https://storage.3.basecamp.com/signed/abc"}
    )
    fake.answers["/signed/abc"] = httpx.Response(401)
    with pytest.raises(ConnectorContentError):
        await read(fake, "upload:900:77:4")


async def test_files_that_grew_or_point_elsewhere() -> None:
    fake = Fake()
    path = "/buckets/77/uploads/4/download/a.txt"
    fake.items["Upload"] = [row("Upload", 4)]
    fake.answers[path] = httpx.Response(200, content=b"x" * (2 * 1024 * 1024))
    assert await read(fake, "upload:900:77:4", max_file_size_mb=1) is None
    fake.items["Upload"] = [row("Upload", 4, filename="a.exe")]
    assert await read(fake, "upload:900:77:4") is None
    fake.items["Upload"] = [row("Upload", 4, download_url="https://storage.3.basecamp.com/a")]
    fake.requests.clear()
    with pytest.raises(ConnectorContentError):
        await read(fake, "upload:900:77:4")
    assert not [r for r in fake.requests if r.url.host != "3.basecampapi.com"]


async def test_items_that_are_not_read() -> None:
    fake = Fake()
    for item in ("nonsense", "card:900:77:1", "message:901:77:1", "message:900:78:1"):
        assert await read(fake, item) is None
    assert await read(fake, "message:900:77:1", include_messages=False) is None
    fake.items["Message"] = [row("Message", 1, status="trashed")]
    with pytest.raises(ConnectorContentError):
        await read(fake, "message:900:77:1")
    fake.projects = []
    with pytest.raises(ConnectorContentError):
        await read(fake, "message:900:77:1")
    # A source of its own names the project.
    fake = Fake()
    assert await read(fake, "message:900:77:1", projects=[])


async def gone(fake: Fake, *ids: str, **settings: Any) -> set[str]:
    return await fake.adapter.find_gone(
        items=[MissingItem(item, "thread") for item in ids],
        provider_source_id=None,
        decrypted_credential=credential(**settings),
    )


async def test_missing_items_are_asked_about_one_by_one() -> None:
    fake = Fake()
    fake.items["Message"] = [
        row("Message", 1),
        row("Message", 2, status="trashed"),
        row("Message", 3, bucket={"id": 5}),
    ]
    odd = row("Message", 4)
    del odd["status"]
    fake.items["Message"].append(odd)
    fake.items["Upload"] = [row("Upload", 6), row("Upload", 7, filename="a.exe")]
    # Closed to the account, and an answer that says nothing about the item.
    fake.answers["/messages/8.json"] = httpx.Response(403)
    fake.answers["/messages/5.json"] = httpx.Response(422)
    ids = [f"message:900:77:{number}" for number in (1, 2, 3, 4, 5, 8, 9)]
    uploads = ["upload:900:77:6", "upload:900:77:7"]

    found = await gone(
        fake, *ids, *uploads, "junk", "message:901:77:1", "message:900:78:1", "todo:900:77:1"
    )

    assert found == {
        "message:900:77:2",
        "message:900:77:3",
        "message:900:77:8",
        "message:900:77:9",
        "upload:900:77:7",
        "junk",
        "message:901:77:1",
        "message:900:78:1",
        "todo:900:77:1",
    }
    fake.projects = [project(dock=[])]
    assert await gone(fake, "message:900:77:1") == {"message:900:77:1"}


async def test_missing_items_stay_when_nothing_can_be_asked() -> None:
    fake = Fake()
    fake.answers["/messages/1.json"] = httpx.Response(503)
    with pytest.raises(ConnectorProviderUnavailableError):
        await gone(fake, "message:900:77:1")
    fake.answers = {"/messages/1.json": httpx.Response(404, headers={"Reason": "Account Inactive"})}
    with pytest.raises(ConnectorPermissionError, match="inactive"):
        await gone(fake, "message:900:77:1")
    fake.projects = []
    with pytest.raises(ConnectorPermissionError):
        await gone(fake, "message:900:77:1")


async def test_items_are_only_read_under_their_project() -> None:
    """The number alone could lead into a project that reading would join."""
    fake = Fake()
    fake.items["Message"] = [row("Message", 1, comments_count=1)]
    await gone(fake, "message:900:77:1")
    await read(fake, "message:900:77:1")
    inside = [path for path in fake.paths() if path != "/900/projects.json"]
    assert len(inside) == 3
    assert all(path.startswith("/900/buckets/77/") for path in inside)


async def groups(fake: Fake, *ids: str, **settings: Any) -> dict[str, list[str]]:
    found = await fake.adapter.fetch_group_members(
        group_ids=ids, decrypted_credential=credential(**settings)
    )
    return {group.group_id: [m.provider_id for m in group.members] for group in found}


async def test_the_people_of_a_project() -> None:
    fake = Fake()
    fake.people = [person(1), person(2, client=True), person(3, personable_type="Agent")]
    expected = {
        "all:900:77": ["1", "2"],
        "team:900:77": ["1"],
        "team:900:78": [],
        "team:901:77": [],
    }
    assert await groups(fake, *expected, "unknown") == expected
    assert fake.paths().count("/900/projects/77/people.json") == 1
    assert await groups(fake, "unknown") == {} == await groups(fake)
    assert await groups(fake, "team:900:77", projects=[]) == {"team:900:77": ["1"]}


async def test_people_that_cannot_be_read_are_left_as_they_are() -> None:
    fake = Fake()
    fake.answers["/projects/77/people.json"] = httpx.Response(404)
    assert await groups(fake, "all:900:77", "team:900:77") == {}
    link = f'<{API}/projects/77/people.json?page=2>; rel="next"'
    fake.answers["/projects/77/people.json"] = httpx.Response(200, json=[], headers={"Link": link})
    assert await groups(fake, "team:900:77") == {}


async def test_who_signed_in() -> None:
    fake = Fake()

    async def who(**settings: Any) -> str | None:
        return await fake.adapter.read_own_account(
            decrypted_credential=credential(**settings), sign_in={}
        )

    fake.answers["/my/profile.json"] = person(42)
    assert await who() == "42"
    assert await who(projects=[]) is None
    for answer in (
        person(42, personable_type="Agent"),
        person("42"),  # type: ignore[arg-type]
        httpx.Response(404),
        httpx.Response(403),
        httpx.Response(404, headers={"Reason": "Account Inactive"}),
    ):
        fake.answers["/my/profile.json"] = answer
        assert await who() is None


ACCOUNTS = {
    "accounts": [
        {"product": "bc3", "id": 900, "name": "Acme"},
        {"product": "bc3", "id": 901},
        {"product": "bcx", "id": 1},
    ]
}


async def test_projects_of_every_account_are_offered() -> None:
    fake = Fake()
    fake.answers["/authorization.json"] = ACCOUNTS
    link = f'<{API}/projects.json?page=2>; rel="next"'
    fake.answers["/projects.json"] = httpx.Response(
        200,
        json=[project(), project(id=78, name="Other"), project(status="trashed")],
        headers={"Link": link},
    )
    found: list[tuple[str, str]] = []
    cursor = None
    cursors = []
    for _ in range(3):
        page = await fake.adapter.discover_sources(
            decrypted_credential=credential(), query=" lap", cursor=cursor
        )
        found += [(s.provider_source_id, s.name) for s in page.sources]
        cursor = page.next_cursor
        cursors.append(cursor)
        if len(cursors) == 1:
            fake.answers["/projects.json"] = [project()]
    assert found[0] == ("900/77", "Laptop (Acme)")
    assert cursors == [f"900|{API}/projects.json?page=2", "901|", None]
    assert fake.requests[0].url.host == "launchpad.37signals.com"
    assert "authorization" in fake.requests[0].headers


async def test_an_account_that_hands_out_nothing_is_passed_over() -> None:
    fake = Fake()
    fake.answers["/authorization.json"] = {"accounts": [{"product": "bc3", "id": 900}]}
    for headers in ({}, {"Reason": "Account Inactive"}):
        fake.answers["/projects.json"] = httpx.Response(404, headers=headers)
        page = await fake.adapter.discover_sources(decrypted_credential=credential())
        assert page.sources == [] and page.next_cursor is None
    for cursor in ("5|", "900|https://evil.example.test/900/x"):
        page = await fake.adapter.discover_sources(decrypted_credential=credential(), cursor=cursor)
        assert page.sources == []
    fake.answers["/authorization.json"] = {"accounts": []}
    with pytest.raises(ConnectorPermissionError):
        await fake.adapter.discover_sources(decrypted_credential=credential())
    fake.answers["/authorization.json"] = []
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.adapter.discover_sources(decrypted_credential=credential())


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(429, headers={"Retry-After": "30"}), ConnectorRateLimitError),
        (httpx.Response(500), ConnectorProviderUnavailableError),
        (httpx.Response(408), ConnectorProviderUnavailableError),
        (httpx.Response(302), ConnectorProviderUnavailableError),
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, content=b"[" * 200_000), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={}), ConnectorProviderUnavailableError),
        (httpx.ConnectError("down"), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(answer: Any, error: type[Exception]) -> None:
    fake = Fake()
    fake.answers["/projects.json"] = answer
    with pytest.raises(error) as raised:
        await fake.listed()
    if isinstance(raised.value, ConnectorRateLimitError):
        assert raised.value.retry_after_seconds == 30


async def test_an_answer_that_is_too_large_or_not_an_object(monkeypatch: Any) -> None:
    from app.domains.connectors.providers.basecamp import client

    fake = Fake()
    fake.answers["/messages/1.json"] = []
    with pytest.raises(ConnectorProviderUnavailableError):
        await read(fake, "message:900:77:1")
    fake.answers["/messages/1.json"] = row("Message", 1, content="x" * 2000)
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 1000)
    with pytest.raises(ConnectorContentError):
        await read(fake, "message:900:77:1")


@pytest.mark.parametrize("token", ["", "two\nwords", "caf\u00e9"])
async def test_a_token_that_cannot_be_sent(token: str) -> None:
    fake = Fake()
    with pytest.raises(ConnectorAuthError):
        await fake.listed(access_token=token)
    assert fake.requests == []


async def test_an_address_that_cannot_be_read_is_not_called() -> None:
    from app.domains.connectors.providers.basecamp.client import _file_host

    with pytest.raises(ConnectorContentError):
        _file_host("https://[oops")


async def test_loose_todos_and_a_list_longer_than_the_pages_read(monkeypatch: Any) -> None:
    from app.domains.connectors.providers.basecamp import reader

    fake = Fake()
    fake.items["Message"] = []
    fake.items["Todo"] = [row("Todo", 3, parent={"type": "Todoset", "title": "To-dos"})]
    (todo,) = await fake.listed()
    found = await read(fake, todo.provider_item_id)
    assert found is not None and b"List:" not in found[0]

    link = f'<{API}/projects.json?page=2>; rel="next"'
    fake.answers["/projects.json"] = httpx.Response(200, json=[], headers={"Link": link})
    monkeypatch.setattr(reader, "MAX_PROJECT_PAGES", 2)
    with pytest.raises(ConnectorPermissionError, match="too many projects"):
        await fake.listed()


async def test_a_very_long_project_list_leaves_calls_for_the_items(monkeypatch: Any) -> None:
    from app.domains.connectors.providers.basecamp import passes

    monkeypatch.setattr(passes, "CALLS_PER_PAGE", 1)
    fake = Fake()
    assert [item.provider_item_id for item in await fake.listed()] == ["message:900:77:1"]
