"""Shortcut: settings, client, listing, texts, and readers."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.shortcut import client as client_module
from app.domains.connectors.providers.shortcut import content as content_module
from app.domains.connectors.providers.shortcut import normalizer
from app.domains.connectors.providers.shortcut.adapter import ShortcutConnectorAdapter
from app.domains.connectors.providers.shortcut.client import (
    ShortcutTooLargeError,
    shortcut_client,
)
from app.domains.connectors.providers.shortcut.config import parse_settings
from app.domains.connectors.providers.shortcut.plugin import ADAPTER
from app.domains.connectors.providers.shortcut.registration import REGISTRATION, TOKEN_PATTERN
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    MissingItem,
)
from tests.connector_contract import setup_problems, shared_state

ORG, CONNECTION, SOURCE = str(uuid4()), str(uuid4()), str(uuid4())
WS = "11111111-1111-1111-1111-111111111111"
OTHER_WS = "22222222-2222-2222-2222-222222222222"
ANN = "33333333-3333-3333-3333-333333333333"
CREDENTIAL = {"api_token": "placeholder-token", "connection_scope": "one"}

Route = Callable[[httpx.Request], httpx.Response] | httpx.Response | dict[str, Any]


def listed(*rows: dict[str, Any], cursor: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"entities": list(rows)}
    if cursor:
        body["next_page_url"] = f"https://elsewhere.test/x?cursor={cursor}"
    return body


def whoami(scopes: object = ("read",), ws: str = WS, slug: str = "acme") -> dict[str, Any]:
    scopes = list(scopes) if isinstance(scopes, tuple) else scopes
    return {"entity": {"authorization": {"scopes": scopes}, "workspace": {"id": ws, "slug": slug}}}


class Api:
    """Answers by path (below ``/api/v4/``); a list of answers is used one by one."""

    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = {"whoami": whoami(), **routes}
        self.calls: list[httpx.URL] = []
        self.adapter = ShortcutConnectorAdapter(transport=httpx.MockTransport(self))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.host == "api.app.shortcut.com"
        assert request.headers["authorization"] == "Bearer placeholder-token"
        self.calls.append(request.url)
        answer = self.routes.get(request.url.path.removeprefix("/api/v4/"), httpx.Response(404))
        if isinstance(answer, list):
            answer = answer.pop(0)
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    async def page(
        self, cursor: dict[str, Any] | None = None, *, delta: bool = False, **settings: Any
    ) -> Any:
        read = self.adapter.delta_sync if delta else self.adapter.list_items
        return await read(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=SOURCE,
            provider_source_id=None,
            decrypted_credential={**CREDENTIAL, **settings},
            cursor=cursor or {},
            page_size=100,
        )

    async def text(self, item_id: str, **settings: Any) -> str:
        found = await self.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type="text/plain",
            decrypted_credential={**CREDENTIAL, **settings},
        )
        assert found is not None
        assert found[2] == "text/plain"
        return found[0].decode()


def story(number: int = 1, **more: Any) -> dict[str, Any]:
    return {
        "id": number,
        "name": f"Story {number}",
        "description": "Body",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        **more,
    }


def empty_lists(**routes: Any) -> dict[str, Any]:
    names = ("stories", "epics", "iterations", "objectives")
    return {**{f"acme/{name}": listed() for name in names}, **routes}


# -- settings and registration -------------------------------------------------------


def test_registration_is_complete() -> None:
    assert setup_problems(REGISTRATION, ADAPTER) == []
    assert shared_state(ADAPTER) == []


@pytest.mark.parametrize(
    ("token", "fits"),
    [
        ("sct_r_acme_abcdefgh", True),
        ("sct_ro_acme_abcdefgh", True),
        ("sct_rw_acme_abcdefgh", False),
        ("sct_rwa_acme_abcdefgh", False),
        ("sct_c_acme_abcdefgh", False),
        ("0f8fad5b-d9cb-469f-a165-70867728950e", False),
    ],
)
def test_only_read_only_tokens_are_taken(token: str, fits: bool) -> None:
    sign_in = REGISTRATION.sign_in
    assert sign_in is not None
    assert sign_in.fields[0].pattern == f"^{TOKEN_PATTERN}$"
    assert bool(re.fullmatch(TOKEN_PATTERN, token)) is fits


def test_settings() -> None:
    assert parse_settings({}).kinds() == ("story", "epic", "iteration", "objective")
    chosen = parse_settings(
        {"include_epics": "false", "include_planning": False, "include_documents": True}
    )
    # Docs can be private and the API does not say which are, so no setting reads them.
    assert chosen.kinds() == ("story",)
    assert "include_documents" not in REGISTRATION.config_schema["properties"]
    assert chosen.fingerprint() != parse_settings({}).fingerprint()
    with pytest.raises(ConnectorPermissionError, match="true or false"):
        parse_settings({"include_archived": "yes"})


# -- token and workspace -------------------------------------------------------------


@pytest.mark.parametrize("scopes", [["read", "write"], ["comment-write"], [], None, "read"])
async def test_a_token_that_may_write_is_refused(scopes: object) -> None:
    api = Api({"whoami": whoami(scopes)})
    with pytest.raises(ConnectorAuthError, match="not read-only"):
        await api.page()
    assert len(api.calls) == 1


@pytest.mark.parametrize("answer", [whoami(ws="x"), whoami(slug="a/../b"), {"entity": {}}])
async def test_an_unnamed_workspace_ends_the_run(answer: dict[str, Any]) -> None:
    api = Api({"whoami": answer})
    with pytest.raises((ConnectorProviderUnavailableError, ConnectorAuthError)):
        await api.page()


async def test_without_a_token_nothing_is_asked() -> None:
    with pytest.raises(ConnectorAuthError, match="missing"):
        async with shortcut_client({}):
            raise AssertionError("no client without a token")


# -- client --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(302, headers={"location": "https://evil.test"}), "unavailable"),
        (httpx.Response(408), "unavailable"),
        (httpx.Response(503), "unavailable"),
        (httpx.Response(200, text="<html>"), "unavailable"),
        (httpx.Response(200, json=[]), "unavailable"),
        (httpx.Response(200, json={"entity": None}), "unavailable"),
    ],
)
async def test_every_refusal_has_its_error(answer: httpx.Response, error: Any) -> None:
    expected = ConnectorProviderUnavailableError if error == "unavailable" else error
    api = Api({"whoami": answer})
    with pytest.raises(expected) as caught:
        await api.page()
    assert "placeholder-token" not in str(caught.value)


async def test_network_trouble_is_temporary() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated", request=request)

    with pytest.raises(ConnectorProviderUnavailableError):
        await Api({"whoami": fail}).page()


@pytest.mark.parametrize(("headers", "wait"), [({}, 60), ({"retry-after": "44"}, 44)])
async def test_limits_say_how_long_to_wait(headers: dict[str, str], wait: int) -> None:
    api = Api({"whoami": httpx.Response(429, headers=headers)})
    with pytest.raises(ConnectorRateLimitError) as caught:
        await api.page()
    assert caught.value.retry_after_seconds == wait


@pytest.mark.parametrize(
    "body",
    [
        {"entities": None},
        {"entities": ["odd"]},
        {"entities": [], "next_page_url": "https://api.app.shortcut.com/x?page=2"},
        {"entities": [], "next_page_url": 5},
        {"entities": [], "next_page_url": "https://[bad"},
    ],
)
async def test_a_list_that_cannot_be_followed_is_an_error(body: dict[str, Any]) -> None:
    with pytest.raises(ConnectorProviderUnavailableError):
        await Api({"acme/stories": body}).page()


async def test_a_repeated_cursor_is_an_error() -> None:
    api = Api({"acme/stories": listed(story(), cursor="a")})
    first = await api.page()
    with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
        await api.page(first.next_cursor)


@pytest.mark.parametrize("cursors", [["a", "a"], ["a", "b", "a"]])
async def test_a_whole_list_never_loops(cursors: list[str]) -> None:
    pages = [listed(cursor=cursor) for cursor in cursors]
    api = Api({"x": pages})
    async with shortcut_client(CREDENTIAL, httpx.MockTransport(api)) as client:
        with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
            await client.every("x")


async def test_an_endless_list_is_not_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_LIST_PAGES", 2)
    api = Api({"x": [listed(cursor="a"), listed(cursor="b")]})
    async with shortcut_client(CREDENTIAL, httpx.MockTransport(api)) as client:
        with pytest.raises(ShortcutTooLargeError):
            await client.every("x")


# -- listing -------------------------------------------------------------------------


async def test_everything_is_listed_with_its_readers() -> None:
    api = Api(
        empty_lists(
            **{
                "acme/stories": [listed(story(), cursor="c1"), listed(story(2), {"name": "no id"})],
                "acme/objectives": listed({"id": 9, "name": None}),
            }
        )
    )
    first = await api.page()
    second = await api.page(first.next_cursor)
    assert api.calls[-1].params.multi_items() == [("cursor", "c1")]
    assert [item.provider_item_id for item in first.items] == [f"story:{WS}:1"]
    assert first.items[0].access.mode is ItemAccessMode.restricted
    assert [reader.provider_id for reader in first.items[0].access.readers] == [f"members:{WS}"]
    assert first.items[0].source_url == "https://app.shortcut.com/acme/story/1"
    assert [item.provider_item_id for item in second.items] == [f"story:{WS}:2"]
    last = await api.page(second.next_cursor)
    assert not last.has_more and last.next_cursor is None
    assert last.items[0].title == "Objective 9"
    assert last.items[0].source_url == "https://app.shortcut.com/acme/objective/9"


async def test_the_delta_lists_all_and_asks_for_a_full_pass() -> None:
    api = Api(empty_lists(**{"acme/stories": listed(story())}))
    full = await api.page(include_archived=False)
    assert api.calls[1].params["filter"] == "exclude_archived"
    # The cursor of a full pass is not one of the delta, which starts from the beginning.
    delta = await api.page({"owner": "full:else", "kind": 3}, delta=True)
    assert [change.item.content_hash for change in delta.items] == [full.items[0].content_hash]
    while delta.has_more:
        assert not delta.full_pass_needed
        delta = await api.page(delta.next_cursor, delta=True)
    assert delta.full_pass_needed


async def test_a_cursor_of_another_workspace_starts_over() -> None:
    api = Api({"acme/stories": listed(story(), cursor="c1")})
    first = await api.page()
    api.routes["whoami"] = whoami(ws=OTHER_WS)
    again = ShortcutConnectorAdapter(transport=httpx.MockTransport(api))
    api.adapter = again
    await api.page(first.next_cursor)
    assert "cursor" not in api.calls[-1].params


async def test_a_refused_cursor_starts_its_list_again_once() -> None:
    api = Api(
        empty_lists(
            **{
                "acme/stories": [
                    listed(story(), cursor="c1"),
                    httpx.Response(400),
                    listed(story(), cursor="c2"),
                    httpx.Response(422),
                ]
            }
        )
    )
    first = await api.page(include_epics=False, include_planning=False)
    second = await api.page(first.next_cursor, include_epics=False, include_planning=False)
    assert second.next_cursor["again"] is True
    # Refused again: the list is left out; the run read something, so it goes on.
    last = await api.page(second.next_cursor, include_epics=False, include_planning=False)
    assert last.items == [] and not last.has_more


async def test_a_refused_list_is_left_out() -> None:
    api = Api(
        empty_lists(
            **{
                "acme/epics": httpx.Response(403),
                "acme/iterations": httpx.Response(404),
                "acme/objectives": listed({"id": 7, "name": "Aim"}),
            }
        )
    )
    page = await api.page()
    assert [item.provider_item_id for item in page.items] == [f"objective:{WS}:7"]
    assert not page.has_more


async def test_nothing_readable_ends_the_run() -> None:
    api = Api({"acme/stories": httpx.Response(403)})
    with pytest.raises(ConnectorPermissionError, match="read nothing"):
        await api.page(include_epics=False, include_planning=False)


async def test_a_page_too_large_is_asked_again_smaller(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_ANSWER_BYTES", 2000)

    def stories(request: httpx.Request) -> httpx.Response:
        size = int(request.url.params["limit"])
        return httpx.Response(200, json=listed(story(description="x" * 100 * size)))

    api = Api(empty_lists(**{"acme/stories": stories}))
    page = await api.page()
    assert [url.params["limit"] for url in api.calls[1:4]] == ["100", "25", "6"]
    assert len(page.items) == 1
    # Too large even for one record: the list is left out, the others are read.
    monkeypatch.setattr(client_module, "MAX_ANSWER_BYTES", 300)
    api = Api(empty_lists(**{"acme/stories": listed(story(description="x" * 400))}))
    assert (await api.page()).items == []


async def test_empty_lists_do_not_end_the_run_early() -> None:
    api = Api(empty_lists(**{"acme/stories": [listed(cursor=str(n)) for n in range(10)]}))
    page = await api.page()
    assert page.items == [] and page.has_more
    assert len(api.calls) == 11


def test_hashes_are_stable_and_follow_the_text() -> None:
    scope = normalizer.Scope(uuid4(), uuid4(), None)
    workspace = normalizer.Workspace(WS, "acme")

    def digest(**more: Any) -> str:
        item = normalizer.to_item("story", story(**more), workspace, scope)
        assert item is not None
        return item.content_hash

    assert digest() == digest(position=4)
    said = {"total_items": 1, "entities": [{"id": 1, "text": "hi"}]}
    assert digest(comments=said) != digest()
    assert digest(comments=said) != digest(
        comments={"total_items": 1, "entities": [{"id": 1, "text": "ho"}]}
    )
    app = "https://app.shortcut.com/acme/story/1/name"
    item = normalizer.to_item("story", story(app_url=app, updated_at="nonsense"), workspace, scope)
    assert item is not None
    assert item.source_url == app and item.updated_at.year == 1970


@pytest.mark.parametrize(
    "bad", ["story:1", f"page:{WS}:1", "story:ws:1", f"story:{WS}:1/..", f"doc:{WS}:{OTHER_WS}"]
)
async def test_a_strange_id_is_never_asked_for(bad: str) -> None:
    api = Api({})
    found = await api.adapter.download_file_content(
        provider_item_id=bad, mime_type=None, decrypted_credential=CREDENTIAL
    )
    assert found is None and api.calls == []


# -- texts ---------------------------------------------------------------------------


async def test_a_story_has_its_fields_checklist_and_comments() -> None:
    record = story(
        story_type="bug",
        workflow_state={"name": "Doing"},
        team={"name": "Web"},
        epic={"name": "Launch"},
        iterations={"entities": [{"name": "S1"}]},
        owners={"entities": [{"name": "Ann"}]},
        labels={"entities": [{"name": "ui"}, {}]},
        deadline="2026-03-01T00:00:00Z",
        comments={"total_items": 2},
        checklist_items={"total_items": 2},
    )
    comments = listed(
        {"text": "Second", "created_at": "2026-01-03T00:00:00Z"},
        {"text": "First", "author": {"name": "Bo"}, "created_at": "2026-01-02T00:00:00Z"},
        {"text": "Gone", "deleted": True},
    )
    tasks = listed(
        {"description": "later", "position": 2},
        {"description": "done", "completed": True, "position": 1},
        {"position": None},
    )
    api = Api(
        {
            "acme/stories/1": {"entity": record},
            "acme/stories/1/comments": comments,
            "acme/stories/1/checklist-items": tasks,
        }
    )
    text = await api.text(f"story:{WS}:1")
    for line in (
        "Story type: bug",
        "State: Doing",
        "Team: Web",
        "Epic: Launch",
        "Iteration: S1",
        "Owners: Ann",
        "Labels: ui",
        "Deadline: 2026-03-01",
        "Checklist:\n- [x] done\n- [ ] later",
    ):
        assert line in text
    assert text.index("Bo (2026-01-02") < text.index("Unknown (2026-01-03")
    assert "Gone" not in text


async def test_an_epic_has_every_reply() -> None:
    top = {"id": 1, "text": "Top", "comments": {"total_items": 2, "entities": [{"id": 2}]}}
    second = {"id": 2, "text": "Reply", "comments": {"total_items": 0, "entities": []}}
    third = {"id": 3, "text": "Deeper", "comments": {"total_items": 1, "entities": [{"id": 2}]}}
    api = Api(
        {
            "acme/epics/5": {"entity": {"id": 5, "name": "E", "comments": {"total_items": 1}}},
            "acme/epics/5/comments": listed(top, {"text": "no id", "comments": {}}),
            "acme/epics/5/comments/1/comments": listed(second, third, second),
        }
    )
    text = await api.text(f"epic:{WS}:5")
    assert all(word in text for word in ("Top", "Reply", "Deeper", "no id"))
    assert len([url for url in api.calls if url.path.endswith("/1/comments")]) == 1


async def test_a_discussion_too_long_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(content_module, "MAX_REPLY_LISTS", 0)
    top = {"id": 1, "comments": {"total_items": 1, "entities": []}}
    api = Api(
        {
            "acme/epics/5": {"entity": {"id": 5, "name": "E", "comments": {"total_items": 1}}},
            "acme/epics/5/comments": listed(top),
        }
    )
    with pytest.raises(ConnectorContentError, match="longer"):
        await api.text(f"epic:{WS}:5")


async def test_planning_records_have_their_text() -> None:
    iteration = {"name": "S1", "start_date": "2026-01-01", "end_date": "2026-01-14"}
    objective = {"name": "Aim", "state": "to do", "categories": [{"name": "Growth"}]}
    api = Api(
        {
            "acme/iterations/2": {"entity": iteration},
            "acme/objectives/3": {"entity": objective},
        }
    )
    assert "Start: 2026-01-01\nEnd: 2026-01-14" in await api.text(f"iteration:{WS}:2")
    assert "State: to do\nCategories: Growth" in await api.text(f"objective:{WS}:3")


@pytest.mark.parametrize("status", [403, 404, 422])
async def test_an_unreadable_record_is_skipped(status: int) -> None:
    api = Api({"acme/stories/1": httpx.Response(status)})
    with pytest.raises(ConnectorContentError):
        await api.text(f"story:{WS}:1")


async def test_a_record_of_another_workspace_is_not_read() -> None:
    api = Api({})
    with pytest.raises(ConnectorContentError, match="another"):
        await api.text(f"story:{OTHER_WS}:1")
    assert len(api.calls) == 1


# -- what is gone --------------------------------------------------------------------


async def test_only_what_is_surely_gone_is_removed() -> None:
    api = Api(
        {
            "acme/stories": listed(story()),
            "acme/stories/1": {"entity": story()},
            "acme/stories/2": httpx.Response(404),
            "acme/stories/3": httpx.Response(403),
            "acme/stories/4": {"entity": story(4, archived=True)},
            "acme/stories/5": httpx.Response(400),
        }
    )
    ids = [f"story:{WS}:{n}" for n in range(1, 6)]
    others = [f"story:{OTHER_WS}:1", f"epic:{WS}:1", "odd"]
    items = [MissingItem(item_id, "issue") for item_id in ids + others]

    async def gone(**settings: Any) -> set[str]:
        settings = {"include_epics": False, **settings}
        return await api.adapter.find_gone(
            items=items,
            provider_source_id=None,
            decrypted_credential={**CREDENTIAL, **settings},
        )

    # A record the token may not read any more must not keep its readers.
    assert await gone() == {ids[1], ids[2], *others[:2]}
    assert await gone(include_archived=False) == {*ids[1:4], *others[:2]}
    api.routes["acme/stories/1"] = httpx.Response(503)
    with pytest.raises(ConnectorProviderUnavailableError):
        await gone()


@pytest.mark.parametrize(
    ("answer", "gone"), [(httpx.Response(404), 0), (httpx.Response(403), 2), (listed(), 2)]
)
async def test_a_moved_address_is_not_a_deletion(answer: Any, gone: int) -> None:
    api = Api({"acme/objectives": answer})
    ids = {f"objective:{WS}:{number}" for number in (1, 2)}
    found = await api.adapter.find_gone(
        items=[MissingItem(item_id, "record") for item_id in sorted(ids)],
        provider_source_id=None,
        decrypted_credential=CREDENTIAL,
    )
    assert found == (ids if gone else set())
    assert len([url for url in api.calls if url.path.endswith("/objectives")]) == 1


async def test_a_changed_shape_stores_nothing() -> None:
    renamed = {"id": 1, "title": "Story", "updated_at": "2026-01-02T00:00:00Z"}
    api = Api(
        empty_lists(**{"acme/stories": listed(renamed), "acme/stories/1": {"entity": renamed}})
    )
    with pytest.raises(ConnectorProviderUnavailableError, match="shape"):
        await api.page()
    with pytest.raises(ConnectorProviderUnavailableError, match="shape"):
        await api.text(f"story:{WS}:1")


async def test_text_that_cannot_be_stored_is_cleaned() -> None:
    none = {"total_items": 0, "entities": []}
    odd = story(name="Half \ud83d", description="zero\x00 and \ud83d")
    odd |= {"comments": none, "checklist_items": none}
    answers = {"acme/stories": listed(odd), "acme/stories/1": {"entity": odd}}
    # As JSON escapes, which is how such text arrives.
    api = Api({path: httpx.Response(200, text=json.dumps(body)) for path, body in answers.items()})
    assert (await api.page()).items[0].title == "Half \N{REPLACEMENT CHARACTER}"
    assert "zero and \N{REPLACEMENT CHARACTER}" in await api.text(f"story:{WS}:1")


# -- readers -------------------------------------------------------------------------


def member(number: int, **more: Any) -> dict[str, Any]:
    return {
        "id": f"{number:08d}-0000-0000-0000-000000000000",
        "role": "member",
        "disabled": False,
        "email_address": f"p{number}@example.test",
        **more,
    }


async def members(api: Api, *group_ids: str) -> list[Any]:
    return await api.adapter.fetch_group_members(
        group_ids=group_ids, decrypted_credential=CREDENTIAL
    )


async def test_the_readers_are_the_active_people() -> None:
    rows = [
        member(1, role="owner"),
        member(2, role="observer"),
        member(3, role="admin", email_address=None),
        member(4, disabled=True),
        member(5, disabled=None),
        member(6, agent={"assignable": True}),
        member(7, role="guest"),
        member(8, id="x"),
        member(9, email_address="x" * 321 + "@a"),
    ]
    api = Api({"acme/members": listed(*rows)})
    old = f"members:{OTHER_WS}"
    found = await members(api, f"members:{WS}", old)
    assert api.calls[1].params["filter"] == "exclude_disabled"
    assert [person.email for person in found[0].members] == [
        "p1@example.test",
        "p2@example.test",
        None,
        None,
    ]
    assert found[1].group_id == old and found[1].members == ()


@pytest.mark.parametrize(
    "answer", [httpx.Response(403), httpx.Response(404), listed(), listed(member(1, disabled=True))]
)
async def test_a_group_that_cannot_be_read_is_left_out(answer: Any) -> None:
    assert await members(Api({"acme/members": answer}), f"members:{WS}") == []
